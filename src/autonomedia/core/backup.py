"""Verified database backups, retention and restore.

Backups live in ``backups/`` next to the database, one file each, named
``autonomedia-<UTC time>-<reason>.db``. Every backup is written with
``VACUUM INTO`` (a consistent, compact copy taken while the app runs) and
then opened and ``integrity_check``-ed; a copy that fails is deleted and the
call raises, so a listed backup is always a restorable one.

Taken: before every migration of a database that holds data, before every
restore, daily while the app runs, and on demand (``autonomedia-ideas backup``).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sqlite3
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from autonomedia.core import database, events
from autonomedia.core.config import settings
from autonomedia.core.timeutil import daily_due

logger = logging.getLogger("autonomedia.backup")

_STAMP = "%Y%m%dT%H%M%S"
_NAME = re.compile(r"^autonomedia-(\d{8}T\d{6})(\d{3})Z-[a-z0-9-]+\.db$")


class BackupError(RuntimeError):
    """A backup could not be written, verified or restored."""


def backup_dir() -> Path:
    """The ``backups`` folder beside the database file."""
    return settings.db_path.parent / "backups"


def _verify(path: Path) -> None:
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"{path.name} is not a readable database: {exc}") from exc
    if result != "ok":
        raise BackupError(f"{path.name} failed integrity_check: {result}")


def _taken_at(path: Path) -> datetime | None:
    match = _NAME.match(path.name)
    if match is None:
        return None
    stamp = datetime.strptime(match.group(1), _STAMP).replace(tzinfo=UTC)
    return stamp + timedelta(milliseconds=int(match.group(2)))


def list_backups() -> list[Path]:
    """Backups, newest first; files that do not follow the naming are ignored."""
    folder = backup_dir()
    if not folder.is_dir():
        return []
    dated = [(when, path) for path in folder.iterdir() if (when := _taken_at(path))]
    return [path for _, path in sorted(dated, reverse=True)]


def latest_backup_at() -> datetime | None:
    """When the newest backup was taken, from its file name; ``None`` if none."""
    backups = list_backups()
    return _taken_at(backups[0]) if backups else None


def prune(keep: int) -> list[Path]:
    """Delete all but the newest ``keep`` backups; return what was removed."""
    removed = list_backups()[keep:]
    for path in removed:
        path.unlink(missing_ok=True)
    return removed


def create(reason: str) -> Path:
    """Write, verify and keep one backup; prune to ``backups_keep``."""
    slug = re.sub(r"[^a-z0-9-]+", "-", reason.lower()).strip("-") or "manual"
    folder = backup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    while True:  # two backups in one millisecond must not share a name
        now = datetime.now(UTC)
        stamp = f"{now.strftime(_STAMP)}{now.microsecond // 1000:03d}"
        path = folder / f"autonomedia-{stamp}Z-{slug}.db"
        if not path.exists():
            break
    with database._db_lock:
        conn = database.get_pool()
        if conn.in_transaction:
            conn.commit()  # VACUUM cannot run inside a transaction
        try:
            conn.execute("VACUUM INTO ?", (str(path),))
        except sqlite3.Error as exc:
            path.unlink(missing_ok=True)
            raise BackupError(f"backup failed: {exc}") from exc
    try:
        _verify(path)
    except BackupError:
        path.unlink(missing_ok=True)
        raise
    removed = prune(settings.backups_keep)
    detail = {
        "path": str(path),
        "bytes": path.stat().st_size,
        "reason": slug,
        "pruned": len(removed),
    }
    logger.info("backup written", extra=detail)
    _record_if_logged("backup.created", **detail)
    return path


def _record_if_logged(kind: str, **data: Any) -> None:
    """Record an event when the database already has an event log.

    A backup taken before the migration that creates ``events`` (or from
    inside ``migrate``) cannot go through ``events.record``, which migrates;
    it writes on the open connection instead, or is only logged.
    """
    with database._db_lock:
        conn = database.get_pool()
        has_log = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'"
        ).fetchone()
        if has_log:
            events.insert(conn, kind, **data)
            conn.commit()


def restore(source: Path) -> Path:
    """Replace the live database with ``source``; return the pre-restore backup.

    The caller must hold the instance lock (no app or scheduler running): the
    file is swapped underneath the shared connection, which is closed first.
    """
    source = Path(source)
    _verify(source)
    safety = create("pre-restore")
    target = settings.db_path
    staged = target.with_name(f".{target.name}.restoring")
    shutil.copy2(source, staged)
    with database._db_lock:
        database.close_connection()
        for suffix in ("-wal", "-shm"):
            Path(f"{target}{suffix}").unlink(missing_ok=True)
        os.replace(staged, target)
    database.init_db()  # an older backup is migrated forward (after its own backup)
    logger.warning(
        "database restored", extra={"source": str(source), "safety": str(safety)}
    )
    events.record("backup.restored", source=str(source), safety=str(safety))
    return safety


def backup_due(last: datetime | None, now: datetime) -> bool:
    """True when no backup exists or the last is ``timeutil.DAILY_AFTER`` (20 h) old."""
    return daily_due(last, now)


async def run_maintenance(stop: asyncio.Event, *, interval: float = 3600) -> None:
    """Daily backup, then daily retention; check again every ``interval`` s."""
    from autonomedia.core import retention  # local: retention is optional here

    while not stop.is_set():
        # Any error ends one pass, never the loop (audit v2.0 B1): a locked
        # database or a failed settings read used to kill this task silently.
        try:
            if backup_due(latest_backup_at(), datetime.now(UTC)):
                await asyncio.to_thread(create, "daily")
        except Exception as exc:  # noqa: BLE001 - never end the maintenance loop
            logger.exception("daily backup failed")
            with suppress(Exception):
                await asyncio.to_thread(events.record, "backup.failed", error=str(exc))
        try:
            if retention.due(
                await asyncio.to_thread(retention.last_run), datetime.now(UTC)
            ):
                await asyncio.to_thread(retention.run)
        except Exception as exc:  # noqa: BLE001 - never end the maintenance loop
            logger.exception("retention run failed")
            with suppress(Exception):
                await asyncio.to_thread(
                    events.record, "retention.failed", error=str(exc)
                )
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)
