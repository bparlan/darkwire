"""Post history: compose and publish rows, retries, latest posts."""

from datetime import UTC, datetime
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.ideas import _verified_platforms
from autonomedia.core.events import PUBLISH_OUTCOME_KINDS
from autonomedia.core.events import insert as _event
from autonomedia.core.status import (
    ATTEMPTING,
    COMPOSED,
    FAILED,
    NEEDS_AUTH,
    NEEDS_REVIEW,
    POSTED,
    PUBLISHED,
    READY_TO_POST,
)

#: The event a failed publish attempt writes (never a failed compose).
PUBLISH_FAILED_EVENT = PUBLISH_OUTCOME_KINDS[FAILED]

# Retry policy shared by the scheduler loop and manual one-shot posting.
MAX_ATTEMPTS = 3


BACKOFF_BASE_SECONDS = 60


def record_post(
    idea_id: str,
    platform: str,
    success: bool,
    error: str | None = None,
    url: str | None = None,
    content_id: str | None = None,
    observed_text: str | None = None,
    evidence_path: str | None = None,
) -> int:
    """Record exactly one posting attempt and update the retry state.

    This is the single record path shared by the scheduler loop and manual
    posting. Every attempt appends one ``post_history`` row. On success the
    idea closes as ``posted`` once every verified platform has a success row.
    On failure the attempt counter grows; reaching ``MAX_ATTEMPTS`` makes the
    idea terminally ``failed`` so it is never re-queued.

    Returns the idea's current consecutive-failure count (0 after success).
    """
    with _db_lock:
        conn = get_pool()
        now = datetime.now(UTC).isoformat()
        conn.execute(
            """
            INSERT INTO post_history (
                idea_id, platform, status, error_log, published_url,
                last_posted_at, content_id, observed_text, evidence_path
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                idea_id,
                platform,
                POSTED if success else FAILED,
                error,
                url,
                now if success else None,
                content_id,
                observed_text,
                evidence_path,
            ),
        )
        row = conn.execute(
            "SELECT status, verification_status, attempt_count FROM ideas WHERE id = ?",
            (idea_id,),
        ).fetchone()
        if row is None:
            conn.commit()
            return 0
        if success:
            verified = _verified_platforms(row["verification_status"])
            posted = {
                r["platform"]
                for r in conn.execute(
                    "SELECT DISTINCT platform FROM post_history "
                    "WHERE idea_id = ? AND status IN (?, ?)",
                    (idea_id, POSTED, PUBLISHED),
                ).fetchall()
            }
            status = POSTED if verified <= posted else READY_TO_POST
            conn.execute(
                "UPDATE ideas SET status = ?, attempt_count = 0 WHERE id = ?",
                (status, idea_id),
            )
            conn.commit()
            return 0

        attempts = int(row["attempt_count"] or 0) + 1
        if attempts >= MAX_ATTEMPTS and row["status"] != POSTED:
            conn.execute(
                "UPDATE ideas SET attempt_count = ?, last_attempt_at = ?, "
                "status = ? WHERE id = ?",
                (attempts, now, FAILED, idea_id),
            )
        else:
            conn.execute(
                "UPDATE ideas SET attempt_count = ?, last_attempt_at = ? WHERE id = ?",
                (attempts, now, idea_id),
            )
        conn.commit()
        return attempts


def has_compose_attempt(idea_id: str, platform: str, content_id: str) -> bool:
    """Return True when this exact draft was already typed for the platform."""
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT 1 FROM post_history "
            "WHERE idea_id = ? AND platform = ? AND status = ? AND content_id = ? "
            "LIMIT 1",
            (idea_id, platform, COMPOSED, content_id),
        ).fetchone()
    return row is not None


PUBLISH_STATUSES = (ATTEMPTING, PUBLISHED, FAILED, NEEDS_AUTH, NEEDS_REVIEW)


def latest_publish_attempt(content_id: str) -> dict[str, Any] | None:
    """The newest publish attempt for one content (compose checks excluded)."""
    placeholders = ", ".join("?" for _ in PUBLISH_STATUSES)
    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT id, platform, status, published_url, error_log, evidence_path, "
                "created_at, last_posted_at FROM post_history "
                f"WHERE content_id = ? AND status IN ({placeholders}) "
                "ORDER BY id DESC LIMIT 1",
                (content_id, *PUBLISH_STATUSES),
            )
            .fetchone()
        )
        return dict(row) if row else None


def latest_compose_attempt(idea_id: str, platform: str) -> dict[str, Any] | None:
    """Return the newest compose attempt for one idea and platform, if any.

    Compose rows are the ones carrying a ``content_id``: they hold the text read
    back from the composer and the evidence screenshot path, which is what the
    operator inspects when a draft and the post box disagree.
    """
    with _db_lock:
        row = (
            get_pool()
            .execute(
                """
            SELECT id, idea_id, platform, status, error_log, content_id,
                   observed_text, evidence_path, created_at
            FROM post_history
            WHERE idea_id = ? AND platform = ? AND content_id IS NOT NULL
            ORDER BY id DESC LIMIT 1
            """,
                (idea_id, platform),
            )
            .fetchone()
        )
        return dict(row) if row else None


def record_compose(
    idea_id: str,
    platform: str,
    *,
    success: bool,
    error: str | None = None,
    content_id: str | None = None,
    observed_text: str | None = None,
    evidence_path: str | None = None,
) -> int:
    """Record one compose attempt without closing or reopening the idea.

    Composing publishes nothing, so a success leaves the idea status untouched
    (an approved idea stays publishable) and resets the failure streak. A
    failure grows ``attempt_count``; only a ``ready_to_post`` idea is parked as
    ``failed`` once the retry budget is exhausted.

    Returns the idea's current consecutive-failure count (0 after success).
    """
    with _db_lock:
        conn = get_pool()
        now = datetime.now(UTC).isoformat()
        conn.execute(
            """
            INSERT INTO post_history (
                idea_id, platform, status, error_log, content_id,
                observed_text, evidence_path
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                idea_id,
                platform,
                COMPOSED if success else FAILED,
                error,
                content_id,
                observed_text,
                evidence_path,
            ),
        )
        _event(
            conn,
            "compose.prepared" if success else "compose.failed",
            platform=platform,
            idea_id=idea_id,
            content_id=content_id,
            error=error,
            evidence=evidence_path,
        )
        row = conn.execute(
            "SELECT status, attempt_count FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        if row is None:
            conn.commit()
            return 0
        if success:
            conn.execute("UPDATE ideas SET attempt_count = 0 WHERE id = ?", (idea_id,))
            conn.commit()
            return 0

        attempts = int(row["attempt_count"] or 0) + 1
        if attempts >= MAX_ATTEMPTS and row["status"] == READY_TO_POST:
            conn.execute(
                "UPDATE ideas SET attempt_count = ?, last_attempt_at = ?, "
                "status = ? WHERE id = ?",
                (attempts, now, FAILED, idea_id),
            )
        else:
            conn.execute(
                "UPDATE ideas SET attempt_count = ?, last_attempt_at = ? WHERE id = ?",
                (attempts, now, idea_id),
            )
        conn.commit()
        return attempts


def mark_posted(idea_id: str, platform: str, url: str | None) -> None:
    """Record a successful post through the shared record path."""
    record_post(idea_id, platform, True, url=url)


def release_claim(idea_id: str, status: str = NEEDS_REVIEW) -> None:
    """Legacy no-op kept for callers that never inserted a history row."""
    return None


def get_post_history(idea_id: str) -> list[dict[str, Any]]:
    """Return every recorded attempt for an idea, newest first."""
    with _db_lock:
        conn = get_pool()
        rows = conn.execute(
            """
            SELECT id, idea_id, platform, status, error_log, published_url,
                   execution_duration, last_posted_at, content_id,
                   observed_text, evidence_path, created_at
            FROM post_history
            WHERE idea_id = ?
            ORDER BY id DESC
            """,
            (idea_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def latest_posts_for_ideas(
    idea_ids: list[str],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Return each idea's newest attempt per platform, keyed by idea and platform."""
    if not idea_ids:
        return {}
    placeholders = ",".join("?" for _ in idea_ids)
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                f"""
            SELECT p.idea_id, p.platform, p.status, p.error_log, p.created_at,
                   p.content_id, p.published_url, p.evidence_path,
                   p.last_posted_at,
                   (SELECT published.published_url FROM post_history published
                    WHERE published.idea_id = p.idea_id
                      AND published.platform = p.platform
                      AND published.status = 'published'
                    ORDER BY published.id DESC LIMIT 1) AS last_published_url
            FROM post_history p
            JOIN (
                SELECT MAX(id) AS id FROM post_history
                WHERE idea_id IN ({placeholders})
                GROUP BY idea_id, platform
            ) newest ON newest.id = p.id
            """,
                idea_ids,
            )
            .fetchall()
        )
    result: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        result.setdefault(row["idea_id"], {})[row["platform"]] = {
            "status": row["status"],
            "error_log": row["error_log"],
            "created_at": row["created_at"],
            "content_id": row["content_id"],
            "published_url": row["published_url"],
            "last_published_url": row["last_published_url"],
            "evidence_path": row["evidence_path"],
            "last_posted_at": row["last_posted_at"],
        }
    return result


def recent_failed_attempts(content_id: str, *, since: datetime) -> int:
    """Count failed publish attempts for one content since an injected time.

    Only publish attempts count (audit B10): a failed compose writes a
    ``failed`` history row too, but it clicked nothing and must not move the
    draft toward the three-failure halt. A publish attempt's failure is the
    ``publish.failed`` event ``finish_publish_attempt`` writes with it, in the
    same transaction; a compose failure writes ``compose.failed`` instead.
    """
    with _db_lock:
        row = (
            get_pool()
            .execute(
                """
            SELECT COUNT(*) FROM events
            WHERE kind = ? AND content_id = ?
              AND julianday(ts) >= julianday(?)
            """,
                (PUBLISH_FAILED_EVENT, content_id, since.isoformat()),
            )
            .fetchone()
        )
        return int(row[0]) if row else 0
