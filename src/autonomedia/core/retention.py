"""Daily retention: keep the runtime bounded without losing history (F12, D9).

* **Events** older than ``events_days`` are appended to a gzip JSON-lines
  archive, one file per month (``storage/archive/events/events-YYYY-MM``),
  and deleted only after the archive is written and flushed. Appending to a
  gzip file adds a member; ``gzip.open`` reads every member back in order.
* **Screenshots** older than ``screenshots_days`` are deleted, except the
  evidence of a published post: that is the post's proof and is kept.
* **Images** (``media`` rows and their files) that no idea and no draft
  has referenced for ``MEDIA_GRACE_DAYS`` are deleted, and so are files in the
  media folder that no row names (audit B8). A draft keeps its image for as
  long as the draft exists, published or not.
* **Chat proposals** (suggestion cards from the chat panel) are deleted
  :data:`CHAT_DECIDED_DAYS` after they were answered, and
  :data:`CHAT_OPEN_DAYS` after they were made if never answered. Rule cards
  stay: a dismissed one is what keeps its proposal closed.
* Logs rotate on their own (P1.2); backups are pruned to ``backups_keep`` when
  one is written (P0.4); ``post_history`` is history and is never pruned.

The maintenance loop calls :func:`run` when :func:`due` says a day has passed.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import logging
import os
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from autonomedia.core import database, events
from autonomedia.core.config import PROJECT_ROOT, project_path, settings
from autonomedia.core.timeutil import daily_due

logger = logging.getLogger("autonomedia.retention")

SCREENSHOT_DIR = PROJECT_ROOT / "storage" / "screenshots"
ARCHIVE_DIR = PROJECT_ROOT / "storage" / "archive" / "events"
SCREENSHOT_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".html"})
LAST_RUN_FLAG = "retention_at"
#: Days an answered chat proposal is kept, and an unanswered one stays open.
CHAT_DECIDED_DAYS = 30
CHAT_OPEN_DAYS = 14
#: How long an image no idea or draft uses is kept before it is collected.
MEDIA_GRACE_DAYS = 7
_SQL_STAMP = "%Y-%m-%d %H:%M:%S"


def due(last: datetime | None, now: datetime) -> bool:
    """True when retention never ran or last ran ``timeutil.DAILY_AFTER`` (20 h) ago."""
    return daily_due(last, now)


def last_run() -> datetime | None:
    """When retention last ran, from its runtime flag; ``None`` if unset or bad."""
    raw = database.runtime_flag(LAST_RUN_FLAG)
    try:
        return datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _cutoff(now: datetime, days: int) -> datetime:
    return now - timedelta(days=days)


def _archived_ids(path: Path) -> tuple[list[str], set[int]]:
    """The lines of a month's archive and the event ids it already holds.

    An unreadable tail (a crash mid-write before this was atomic) keeps the
    lines read so far; the rows it lost are still in the database.
    """
    lines: list[str] = []
    ids: set[int] = set()
    if not path.exists():
        return lines, ids
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                lines.append(line if line.endswith("\n") else line + "\n")
                with contextlib.suppress(ValueError, KeyError, TypeError):
                    ids.add(int(json.loads(line)["id"]))
    except (OSError, EOFError):
        logger.warning("archive has an unreadable tail", extra={"path": str(path)})
    return lines, ids


def _write_month(path: Path, items: list[dict[str, Any]]) -> None:
    """Rewrite one month's archive with ``items`` added, atomically.

    Rows already in the file are skipped, so a run that crashed after writing
    but before deleting never duplicates them (audit v2.0 B15); the new file
    replaces the old one only once it is complete.
    """
    lines, ids = _archived_ids(path)
    lines += [
        json.dumps(item, sort_keys=True, default=str) + "\n"
        for item in items
        if int(item["id"]) not in ids
    ]
    partial = path.with_name(path.name + ".partial")
    with gzip.open(partial, "wt", encoding="utf-8") as handle:
        handle.writelines(lines)
    os.replace(partial, path)


def _archive_events(cutoff: datetime, *, dry_run: bool) -> tuple[int, list[str]]:
    stamp = cutoff.astimezone(UTC).isoformat(timespec="milliseconds")
    with database._db_lock:
        rows = (
            database.get_pool()
            .execute("SELECT * FROM events WHERE ts < ? ORDER BY id", (stamp,))
            .fetchall()
        )
    if dry_run or not rows:
        return len(rows), []
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        item = dict(row)
        item["data"] = json.loads(item["data"] or "{}")
        by_month[str(item["ts"])[:7]].append(item)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    # Old events never change, so the files are written without the lock.
    for month, items in sorted(by_month.items()):
        path = ARCHIVE_DIR / f"events-{month}.jsonl.gz"
        _write_month(path, items)
        written.append(str(path))
    # Delete exactly the rows written above, only after every file is in place.
    with database._db_lock:
        conn = database.get_pool()
        conn.executemany(
            "DELETE FROM events WHERE id = ?", [(row["id"],) for row in rows]
        )
        conn.commit()
    return len(rows), written


def _proof_paths() -> set[Path]:
    with database._db_lock:
        rows = (
            database.get_pool()
            .execute(
                "SELECT evidence_path FROM post_history "
                "WHERE status = 'published' AND evidence_path IS NOT NULL"
            )
            .fetchall()
        )
    proofs: set[Path] = set()
    for (stored,) in rows:
        path = Path(stored)
        proofs.add((path if path.is_absolute() else project_path(stored)).resolve())
    return proofs


def _prune_screenshots(cutoff: datetime, *, dry_run: bool) -> dict[str, int]:
    result = {"deleted": 0, "kept_as_proof": 0, "bytes": 0}
    if not SCREENSHOT_DIR.is_dir():
        return result
    proofs = _proof_paths()
    limit = cutoff.timestamp()
    for path in SCREENSHOT_DIR.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in SCREENSHOT_SUFFIXES:
            continue
        stat = path.stat()
        if stat.st_mtime >= limit:
            continue
        if path.resolve() in proofs:
            result["kept_as_proof"] += 1
            continue
        result["deleted"] += 1
        result["bytes"] += stat.st_size
        if not dry_run:
            path.unlink(missing_ok=True)
    return result


def collect_media(cutoff: datetime, *, dry_run: bool) -> dict[str, int]:
    """Delete images nothing references since before ``cutoff`` (audit B8).

    A row goes only when no idea and no draft names it; its file in the media
    folder goes with it. Files in the media folder that no row names (a crash
    between writing and recording) go once they are older than ``cutoff``.
    Files are matched by name (the SHA-256 of their bytes), so a database
    moved with its folder never makes every file look unknown.
    """
    result = {"rows": 0, "files": 0, "bytes": 0}
    stamp = cutoff.astimezone(UTC).strftime(_SQL_STAMP)
    candidates = database.unreferenced_media(stamp)
    rows = (
        candidates
        if dry_run
        else database.delete_unreferenced_media(
            [row["id"] for row in candidates], stamp
        )
    )
    result["rows"] = len(rows)
    folder = settings.media_dir
    if not folder.is_dir():
        return result
    known = {Path(stored).name for stored in database.media_paths()}
    dropped = {Path(str(row["path"])).name for row in rows}
    limit = cutoff.timestamp()
    for path in folder.iterdir():
        if not path.is_file() or (path.name in known and path.name not in dropped):
            continue
        stat = path.stat()
        if path.name not in dropped and stat.st_mtime >= limit:
            continue  # an unrecorded file still being written, or very new
        result["files"] += 1
        result["bytes"] += stat.st_size
        if not dry_run:
            path.unlink(missing_ok=True)
    return result


def prune_chat_cards(now: datetime, *, dry_run: bool = False) -> int:
    """Delete answered and stale chat proposals (audit v3.0 B8); returns how many."""
    return database.prune_chat_suggestions(
        decided_before=_cutoff(now, CHAT_DECIDED_DAYS).isoformat(),
        open_before=_cutoff(now, CHAT_OPEN_DAYS).isoformat(),
        dry_run=dry_run,
    )


def run(*, now: datetime | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Apply every retention rule once; ``dry_run`` only counts."""
    current = now or datetime.now(UTC)
    events_days = settings.events_days
    screenshots_days = settings.screenshots_days
    archived, files = _archive_events(_cutoff(current, events_days), dry_run=dry_run)
    shots = _prune_screenshots(_cutoff(current, screenshots_days), dry_run=dry_run)
    media = collect_media(_cutoff(current, MEDIA_GRACE_DAYS), dry_run=dry_run)
    chat_cards = prune_chat_cards(current, dry_run=dry_run)
    result: dict[str, Any] = {
        "dry_run": dry_run,
        "events_days": events_days,
        "screenshots_days": screenshots_days,
        "events_archived": archived,
        "archive_files": files,
        "screenshots_deleted": shots["deleted"],
        "screenshots_kept_as_proof": shots["kept_as_proof"],
        "bytes_freed": shots["bytes"] + media["bytes"],
        "media_rows_deleted": media["rows"],
        "media_files_deleted": media["files"],
        "chat_cards_deleted": chat_cards,
    }
    if dry_run:
        return result
    database.set_runtime_flag(LAST_RUN_FLAG, current.isoformat())
    if archived or shots["deleted"] or media["rows"] or media["files"] or chat_cards:
        logger.info("retention pruned", extra=result)
        events.record(
            "retention.pruned",
            **{key: value for key, value in result.items() if key != "dry_run"},
        )
    return result
