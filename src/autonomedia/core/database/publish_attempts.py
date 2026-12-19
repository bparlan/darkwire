"""The publish transaction: claim, finish, link, stale attempts."""

import math
import sqlite3
from datetime import UTC, datetime
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.runtime_flags import _set_runtime_flag, halt_flag
from autonomedia.core.events import PUBLISH_OUTCOME_KINDS
from autonomedia.core.events import insert as _event
from autonomedia.core.status import (
    ATTEMPTING,
    NEEDS_AUTH,
    NEEDS_REVIEW,
    PUBLISHED,
)


# --- Publish transaction ----------------------------------------------------
# The content row is the unit of approval and the claim. A unique partial index
# on ``post_history(content_id) WHERE status='attempting'`` makes concurrent
# claims on one content resolve to exactly one winner. Repeats append new
# published rows later; only this in-flight row is unique.
def claim_content_for_publish(
    content_id: str, *, repost: bool = False, retry_review: bool = False
) -> int | None:
    """Reserve one approved, running content row for a publish attempt.

    Returns the new ``attempting`` history id, or ``None`` when the content is
    not approved, is paused at any scope, belongs to an archived idea, or
    another attempt already holds it. Inside the same locked read it also
    refuses (audit A3) a content that already has a ``published`` attempt
    unless ``repost`` (the CLI's ``--repost``), and one whose latest attempt
    is ``needs_review`` (the post may be live) unless ``retry_review`` (an
    operator's explicit retry) or ``repost``. The preflight checks the same
    earlier, but a session probe or a busy browser can run between the two.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            """
            SELECT c.id, c.approved_at, c.paused_at,
                   i.paused_at AS idea_paused_at,
                   i.archived_at AS idea_archived_at,
                   conn.paused_at AS platform_paused_at,
                   EXISTS (SELECT 1 FROM post_history p
                           WHERE p.content_id = c.id AND p.status = ?)
                       AS has_published,
                   (SELECT p.status FROM post_history p
                    WHERE p.content_id = c.id ORDER BY p.id DESC LIMIT 1)
                       AS last_status
            FROM contents c
            JOIN ideas i ON i.id = c.idea_id
            LEFT JOIN connections conn ON conn.platform = c.platform
            WHERE c.id = ?
            """,
            (PUBLISHED, content_id),
        ).fetchone()
        if (
            row is None
            or row["approved_at"] is None
            or row["paused_at"] is not None
            or row["idea_paused_at"] is not None
            or row["idea_archived_at"] is not None
            or row["platform_paused_at"] is not None
            or (row["has_published"] and not repost)
            or (row["last_status"] == NEEDS_REVIEW and not (retry_review or repost))
        ):
            return None
        try:
            cursor = conn.execute(
                "INSERT INTO post_history (idea_id, platform, status, content_id) "
                "SELECT idea_id, platform, ?, id FROM contents WHERE id = ?",
                (ATTEMPTING, content_id),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            return None
        attempt_id = int(cursor.lastrowid or 0)
        _event_for_attempt(conn, "publish.claimed", attempt_id)
        conn.commit()
        return attempt_id


def _event_for_attempt(
    conn: sqlite3.Connection, kind: str, attempt_id: int, **data: Any
) -> None:
    """Write one event naming the attempt, its content, idea and platform."""
    row = conn.execute(
        "SELECT idea_id, platform, content_id FROM post_history WHERE id = ?",
        (attempt_id,),
    ).fetchone()
    _event(
        conn,
        kind,
        platform=row["platform"] if row else None,
        idea_id=row["idea_id"] if row else None,
        content_id=row["content_id"] if row else None,
        attempt_id=attempt_id,
        **data,
    )


def finish_publish_attempt(
    attempt_id: int,
    content_id: str,
    status: str,
    *,
    url: str | None = None,
    observed_text: str | None = None,
    evidence_path: str | None = None,
    error: str | None = None,
    external_id: str | None = None,
) -> bool:
    """Close one history row without changing the idea or content state.

    ``published`` records the permalink and the pacing timestamp. A missing
    credential or an ambiguous outcome raises the global halt, because the next
    automated click would guess. A transient ``failed`` row leaves the halt
    alone and may be retried.

    Only an open row is written (audit A6): ``attempting``, or ``needs_review``
    when the stale sweep parked a slow attempt that was still running; that
    case records ``publish.unparked`` with the park's note. A row already
    closed some other way (the operator recorded its link) is never written
    over: ``publish.finish_refused`` records the outcome that arrived late.
    Returns whether the row was written.
    """
    with _db_lock:
        conn = get_pool()
        now = datetime.now(UTC).isoformat()
        current = conn.execute(
            "SELECT status, error_log FROM post_history WHERE id = ?", (attempt_id,)
        ).fetchone()
        if current is not None and current["status"] not in FINISHABLE_STATUSES:
            _event_for_attempt(
                conn,
                "publish.finish_refused",
                attempt_id,
                status=status,
                found_status=current["status"],
                url=url,
                error=error,
            )
            conn.commit()
            return False
        conn.execute(
            "UPDATE post_history SET status = ?, published_url = ?, "
            "observed_text = ?, evidence_path = ?, error_log = ?, "
            "last_posted_at = ?, external_id = ? WHERE id = ? AND status IN (?, ?)",
            (
                status,
                url,
                observed_text,
                evidence_path,
                error,
                now if status == PUBLISHED else None,
                external_id,
                attempt_id,
                *FINISHABLE_STATUSES,
            ),
        )
        if current is not None and current["status"] == NEEDS_REVIEW:
            _event_for_attempt(
                conn,
                "publish.unparked",
                attempt_id,
                status=status,
                parked=current["error_log"],
            )
        kind = PUBLISH_OUTCOME_KINDS.get(status)
        if kind is not None:
            _event_for_attempt(
                conn, kind, attempt_id, url=url, error=error, evidence=evidence_path
            )
        if status in (NEEDS_AUTH, NEEDS_REVIEW):
            row = conn.execute(
                "SELECT platform FROM post_history WHERE id = ?", (attempt_id,)
            ).fetchone()
            if row is not None:
                _set_runtime_flag(conn, halt_flag(row["platform"]), error or status)
            else:  # no attempt row to name a platform: stop everything
                _set_runtime_flag(conn, "halt", error or status)
        conn.commit()
        return True


#: Rows ``finish_publish_attempt`` may close: in flight, or parked by the stale
#: sweep while the attempt was in fact still running.
FINISHABLE_STATUSES = (ATTEMPTING, NEEDS_REVIEW)


# Attempts whose post may exist: the click happened. ``failed`` and
# ``needs_auth`` rows clicked nothing, so there is no post to link.
LINKABLE_STATUSES = (PUBLISHED, NEEDS_REVIEW)


class AttemptNotLinkable(ValueError):
    """The attempt does not exist, or is not one whose post may exist."""


def _iso_utc(value: str) -> str:
    """A stored SQLite or ISO timestamp as ISO-8601 in UTC."""
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def record_publish_link(content_id: str, attempt_id: int, url: str) -> dict[str, Any]:
    """Record the real link of a post the operator found on the platform.

    Turns a ``needs_review`` attempt into ``published`` with ``url``, or
    corrects the link of a ``published`` one. The pacing time stays the
    attempt's (the post went out then, not now). Halts are left alone:
    clearing one stays the operator's own step. Validating ``url`` is the
    caller's job (``publish.record_link``).
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT id, platform, status, published_url, created_at, last_posted_at "
            "FROM post_history WHERE id = ? AND content_id = ?",
            (attempt_id, content_id),
        ).fetchone()
        if row is None:
            raise AttemptNotLinkable(
                f"attempt {attempt_id} is not a publish attempt of content {content_id}"
            )
        if row["status"] not in LINKABLE_STATUSES:
            raise AttemptNotLinkable(
                f"attempt {attempt_id} is {row['status']}: nothing was published, "
                "so there is no post to link"
            )
        # ``created_at`` is SQLite's ``YYYY-MM-DD HH:MM:SS``; every other
        # writer stores ISO-8601, and MAX/ORDER BY compare the text (D1).
        posted_at = row["last_posted_at"] or _iso_utc(row["created_at"])
        conn.execute(
            "UPDATE post_history SET status = ?, published_url = ?, last_posted_at = ? "
            "WHERE id = ?",
            (PUBLISHED, url, posted_at, attempt_id),
        )
        _event_for_attempt(
            conn,
            "publish.link_recorded",
            attempt_id,
            url=url,
            was_status=row["status"],
            was_url=row["published_url"],
        )
        conn.commit()
        return {
            "attempt_id": attempt_id,
            "platform": row["platform"],
            "status": PUBLISHED,
            "url": url,
            "was_status": row["status"],
            "was_url": row["published_url"],
        }


# How long a claimed attempt may run before the sweep parks it (audit A6). The
# profile lock is taken before the claim, so waiting for a busy browser never
# counts; the clock starts at the claim. The slowest publish types the longest
# browser-published body (LinkedIn's 3,000 characters) at the slowest pace of
# ``PlatformHandler.type_like_human`` (``TYPING_KEY_DELAY_MS`` and
# ``TYPING_WORD_PAUSE_SECONDS`` in core/platform/base.py; worst case one word
# pause every second character), then launches, confirms (permalink, toast)
# and reads the timeline fallback within ``PUBLISH_OVERHEAD_SECONDS``.
# ``tests/unit/test_publish_safety.py`` fails if the typing pace outgrows it.
LONGEST_BODY_CHARS = 3_000
SLOWEST_KEY_SECONDS = 0.140
SLOWEST_WORD_PAUSE_SECONDS = 0.6
PUBLISH_OVERHEAD_SECONDS = 600
LONGEST_PUBLISH_SECONDS = (
    LONGEST_BODY_CHARS * SLOWEST_KEY_SECONDS
    + (LONGEST_BODY_CHARS // 2) * SLOWEST_WORD_PAUSE_SECONDS
    + PUBLISH_OVERHEAD_SECONDS
)
STALE_ATTEMPT_MINUTES = math.ceil(LONGEST_PUBLISH_SECONDS / 60)


def mark_stale_attempts(stale_minutes: int = STALE_ATTEMPT_MINUTES) -> int:
    """Park in-flight attempts older than the longest publish and halt.

    A process that died between the claim and the final write leaves an
    ``attempting`` row. It may have clicked Publish, so the queue must stop
    rather than retry and risk a duplicate. ``stale_minutes`` defaults to
    ``STALE_ATTEMPT_MINUTES``: no live attempt runs that long.
    """
    with _db_lock:
        conn = get_pool()
        stale_rows = conn.execute(
            "SELECT id, platform FROM post_history WHERE status = ? "
            "AND created_at <= datetime('now', ?)",
            (ATTEMPTING, f"-{max(1, stale_minutes)} minutes"),
        ).fetchall()
        stale = [int(row["id"]) for row in stale_rows]
        # Update exactly the rows selected above: reading the clock twice could
        # park a row that crossed the threshold in between without its event.
        conn.executemany(
            "UPDATE post_history SET status = ?, error_log = ? WHERE id = ?",
            [
                (
                    NEEDS_REVIEW,
                    "attempt was interrupted before its outcome was recorded",
                    attempt_id,
                )
                for attempt_id in stale
            ],
        )
        for row in stale_rows:
            _event_for_attempt(conn, "publish.interrupted", int(row["id"]))
            _set_runtime_flag(
                conn,
                halt_flag(row["platform"]) if row["platform"] else "halt",
                "an interrupted publish attempt needs review",
            )
        conn.commit()
        return len(stale)
