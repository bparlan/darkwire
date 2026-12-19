"""The publish transaction: claim, finish, link, stale attempts."""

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
def claim_content_for_publish(content_id: str) -> int | None:
    """Reserve one approved, running content row for a publish attempt.

    Returns the new ``attempting`` history id, or ``None`` when the content is
    not approved, is paused at any scope, or another attempt already holds it.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            """
            SELECT c.id, c.approved_at, c.paused_at,
                   i.paused_at AS idea_paused_at,
                   conn.paused_at AS platform_paused_at
            FROM contents c
            JOIN ideas i ON i.id = c.idea_id
            LEFT JOIN connections conn ON conn.platform = c.platform
            WHERE c.id = ?
            """,
            (content_id,),
        ).fetchone()
        if (
            row is None
            or row["approved_at"] is None
            or row["paused_at"] is not None
            or row["idea_paused_at"] is not None
            or row["platform_paused_at"] is not None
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
) -> None:
    """Close one history row without changing the idea or content state.

    ``published`` records the permalink and the pacing timestamp. A missing
    credential or an ambiguous outcome raises the global halt, because the next
    automated click would guess. A transient ``failed`` row leaves the halt
    alone and may be retried.
    """
    with _db_lock:
        conn = get_pool()
        now = datetime.now(UTC).isoformat()
        conn.execute(
            "UPDATE post_history SET status = ?, published_url = ?, "
            "observed_text = ?, evidence_path = ?, error_log = ?, "
            "last_posted_at = ?, external_id = ? WHERE id = ?",
            (
                status,
                url,
                observed_text,
                evidence_path,
                error,
                now if status == PUBLISHED else None,
                external_id,
                attempt_id,
            ),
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


# Attempts whose post may exist: the click happened. ``failed`` and
# ``needs_auth`` rows clicked nothing, so there is no post to link.
LINKABLE_STATUSES = (PUBLISHED, NEEDS_REVIEW)


class AttemptNotLinkable(ValueError):
    """The attempt does not exist, or is not one whose post may exist."""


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
        posted_at = row["last_posted_at"] or row["created_at"]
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


def mark_stale_attempts(stale_minutes: int = 10) -> int:
    """Park in-flight attempts older than the crash window and halt.

    A process that died between the claim and the final write leaves an
    ``attempting`` row. It may have clicked Publish, so the queue must stop
    rather than retry and risk a duplicate.
    """
    with _db_lock:
        conn = get_pool()
        stale = [
            int(row[0])
            for row in conn.execute(
                "SELECT id FROM post_history WHERE status = ? "
                "AND created_at <= datetime('now', ?)",
                (ATTEMPTING, f"-{max(1, stale_minutes)} minutes"),
            ).fetchall()
        ]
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
        for attempt_id in stale:
            _event_for_attempt(conn, "publish.interrupted", attempt_id)
            row = conn.execute(
                "SELECT platform FROM post_history WHERE id = ?", (attempt_id,)
            ).fetchone()
            _set_runtime_flag(
                conn,
                halt_flag(row["platform"]) if row else "halt",
                "an interrupted publish attempt needs review",
            )
        conn.commit()
        return len(stale)
