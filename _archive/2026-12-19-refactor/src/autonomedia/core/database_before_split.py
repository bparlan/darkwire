"""Async/Sync database operations for the minimal posting system using SQLite.

This module owns the schema (single source of truth) and the posting state
model: platform readiness is derived from ``post_history``, an idea reaches
the terminal ``posted`` status only after every verified platform succeeded,
and cooldown is measured from the latest success, not from row creation.
"""

import json
import sqlite3
import threading
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from autonomedia.browser.session import connection_status
from autonomedia.core.brand_handles import canonical_handle, split_handle
from autonomedia.core.config import CONNECTABLE_PLATFORMS, PLATFORMS, settings
from autonomedia.core.events import PUBLISH_OUTCOME_KINDS
from autonomedia.core.events import insert as _event
from autonomedia.core.idea_kind import KINDS, ONE_SHOT, kind_for_type
from autonomedia.core.status import (
    ATTEMPTING,
    COMPOSED,
    FAILED,
    NEEDS_AUTH,
    NEEDS_REVIEW,
    PENDING_REWRITE,
    POSTED,
    PUBLISHED,
    READY_TO_POST,
    UNINITIALIZED,
)

__all__ = [
    "INIT_SCHEMA",
    "close_connection",
    "approve_content",
    "approve_idea",
    "approve_latest_contents_for_idea",
    "add_idea_platform",
    "remove_idea_platform",
    "archive_idea",
    "unarchive_idea",
    "edit_idea",
    "async_approve_content",
    "async_approve_idea",
    "async_approve_latest_contents_for_idea",
    "async_add_idea_platform",
    "async_remove_idea_platform",
    "async_archive_idea",
    "async_unarchive_idea",
    "async_set_idea_kind",
    "async_set_idea_policy",
    "async_set_platform_publish_state",
    "async_get_content",
    "async_get_contents",
    "async_get_idea",
    "async_get_ideas_by_status",
    "async_idea_summary",
    "async_get_post_history",
    "async_get_ready_ideas",
    "async_init_db",
    "async_latest_contents_for_ideas",
    "async_list_connections",
    "async_claim_content_for_publish",
    "async_clear_halt",
    "async_finish_publish_attempt",
    "async_schedule_snapshot",
    "async_mark_stale_attempts",
    "async_pause_idea",
    "async_pause_platform",
    "async_resume_idea",
    "async_resume_platform",
    "async_runtime_flag",
    "async_set_runtime_flag",
    "async_list_contents",
    "async_mark_posted",
    "async_pause_content",
    "async_resume_content",
    "async_upsert_imported_idea",
    "async_has_compose_attempt",
    "async_latest_compose_attempt",
    "async_record_compose",
    "async_release_claim",
    "async_record_post",
    "async_save_content",
    "async_set_verification",
    "async_store_idea",
    "async_update_idea_status",
    "get_idea",
    "get_ideas_by_status",
    "idea_summary",
    "pause_content",
    "resume_content",
    "upsert_imported_idea",
    "get_post_history",
    "has_compose_attempt",
    "latest_compose_attempt",
    "latest_posts_for_ideas",
    "latest_publish_attempt",
    "record_compose",
    "claim_content_for_publish",
    "clear_halt",
    "delete_runtime_flag",
    "halt_flag",
    "halt_platform",
    "platform_halts",
    "finish_publish_attempt",
    "get_pool",
    "list_connections",
    "list_contents",
    "latest_content",
    "mark_stale_attempts",
    "pause_idea",
    "pause_platform",
    "resume_idea",
    "resume_platform",
    "runtime_flag",
    "schedule_snapshot",
    "set_runtime_flag",
    "save_content",
    "set_platform_publish_state",
    "upsert_connection",
    "get_ready_ideas",
    "init_db",
    "mark_posted",
    "record_post",
    "release_claim",
    "reject_content",
    "set_idea_kind",
    "set_idea_policy",
    "set_verification",
    "store_idea",
    "update_idea_status",
]

# Module-level RLock: guards every public function's execute+commit pair so
# concurrent worker threads cannot interleave on the shared SQLite connection.
_db_lock = threading.RLock()

COLUMNS_STR = (
    "id, topic, base_content, status, platforms, verification_status, "
    "created_at, cooldown_hours, type, source_idea, link_url, batch_id, "
    "hashtags, mentions, ai_rewrites, prepared_content, scheduled_at, "
    "error_log, metadata, attempt_count, last_attempt_at, approved_at, paused_at, "
    "lifetime_days, kind, max_gap_days, archived_at, source_topic_id"
)

# The facts content_state() reads (core/content_state.py), for a content row
# aliased ``c``; correlated subqueries, so any query over contents can add them.
# ``is_latest``: no later row replaces this one. Each variant is its own line
# (``contents.replaces``, schema v5): an edit continues a line, a reserve
# rewrite starts a new one, so several variants of a pair can be live.
CONTENT_FACT_COLUMNS = """
    (SELECT paused_at FROM ideas WHERE id = c.idea_id) AS idea_paused_at,
    (SELECT archived_at FROM ideas WHERE id = c.idea_id) AS idea_archived_at,
    (SELECT paused_at FROM connections WHERE platform = c.platform)
        AS platform_paused_at,
    (SELECT COUNT(*) FROM post_history p
     WHERE p.content_id = c.id AND p.status = 'published') AS published_count,
    (SELECT p.status FROM post_history p
     WHERE p.content_id = c.id ORDER BY p.id DESC LIMIT 1) AS last_attempt_status,
    NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id) AS is_latest,
    c.rejected_at AS rejected_at
"""
# The names CONTENT_FACT_COLUMNS adds, for queries that re-select from a CTE.
CONTENT_FACT_NAMES = (
    "idea_paused_at, idea_archived_at, platform_paused_at, published_count, "
    "last_attempt_status, is_latest, rejected_at"
)

# Retry policy shared by the scheduler loop and manual one-shot posting.
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 60


def _post_history_ddl(table: str = "post_history") -> str:
    """Post history is append-only: one row per platform and attempt."""
    return f"""
CREATE TABLE IF NOT EXISTS {table} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idea_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    status TEXT NOT NULL,
    error_log TEXT,
    published_url TEXT,
    execution_duration REAL,
    last_posted_at TIMESTAMP,
    content_id TEXT,
    observed_text TEXT,
    evidence_path TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);"""


POST_HISTORY_DDL = _post_history_ddl()

INIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'idea',
    status TEXT NOT NULL DEFAULT 'pending_rewrite',
    base_content TEXT,
    source_idea TEXT,
    link_url TEXT,
    batch_id TEXT,
    hashtags TEXT DEFAULT '[]',
    mentions TEXT DEFAULT '{}',
    ai_rewrites TEXT DEFAULT '[]',
    prepared_content TEXT DEFAULT '{}',
    platforms TEXT DEFAULT '[]',
    scheduled_at TIMESTAMP,
    attempt_count INTEGER DEFAULT 0,
    last_attempt_at TIMESTAMP,
    lifetime_days REAL DEFAULT NULL,
    error_log TEXT,
    metadata TEXT DEFAULT '{}',
    verification_status TEXT DEFAULT '{}',
    approved_at TIMESTAMP,
    paused_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    cooldown_hours REAL DEFAULT 168
);

__POST_HISTORY_DDL__

CREATE TABLE IF NOT EXISTS connections (
    platform TEXT PRIMARY KEY,
    profile_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'uninitialized',
    last_check TEXT,
    paused_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS runtime_flags (
    name TEXT PRIMARY KEY,
    value TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS contents (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    spec_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    body TEXT NOT NULL,
    approved_at TIMESTAMP,
    paused_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(idea_id, platform, spec_id)
);

-- v1 baseline only: migration v2 drops it in favour of ``events``.
CREATE TABLE IF NOT EXISTS posting_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idea_id TEXT,
    platform TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    screenshot_path TEXT,
    error_log TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS brands (
    key TEXT PRIMARY KEY COLLATE NOCASE,
    display_name TEXT NOT NULL,
    hashtag TEXT,
    checked_at TIMESTAMP,
    archived_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS brand_handles (
    brand_key TEXT NOT NULL REFERENCES brands(key) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    username TEXT NOT NULL,
    profile_url TEXT,
    PRIMARY KEY (brand_key, platform)
)
""".replace("__POST_HISTORY_DDL__", POST_HISTORY_DDL)

# Module-level connection: tests point AUTONOMEDIA_DB_PATH at a throwaway file
# and call close_connection() between cases.
_conn: sqlite3.Connection | None = None


def _db_path() -> str:
    return str(settings.db_path)


def get_pool() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        path = _db_path()
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        if path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        from autonomedia.core.migrations import migrate  # imports this module

        with _db_lock:
            _conn = conn  # set first: a migration's backup reads it back
            try:
                # Every opening brings the file to the latest schema, so a CLI
                # command that writes before ``init_db`` never meets a missing
                # table. A no-op (one pragma read) when already current.
                migrate(conn)
            except Exception:
                _conn = None
                conn.close()
                raise
            conn.commit()
    return _conn


def close_connection() -> None:
    global _conn
    if _conn is not None:
        _conn.close()
        _conn = None


def _verified_platforms(raw: str | None) -> set[str]:
    """Return verified platform names from a verification_status payload.

    Accepts both the canonical ``{platform: {"verified": bool}}`` shape and
    the legacy ``{platform: bool}`` shape.
    """
    data = json.loads(raw or "{}")

    def verified(value: Any) -> bool:
        if isinstance(value, dict):
            return bool(value.get("verified", False))
        return bool(value)

    return {platform for platform, value in data.items() if verified(value)}


def init_db() -> sqlite3.Connection:
    """Bring the schema to the latest numbered migration (cheap when current)."""
    from autonomedia.core.migrations import migrate  # local: it imports this module

    with _db_lock:
        conn = get_pool()
        migrate(conn)
        conn.commit()
        return conn


def store_idea(
    topic: str,
    base_content: str,
    platforms: list[str],
    cooldown_hours: float = 168.0,
    lifetime_days: float | None = None,
    kind: str = ONE_SHOT,
    max_gap_days: float | None = None,
    source_topic_id: int | None = None,
) -> str:
    """Store a new idea and return its ID.

    ``lifetime_days`` is the repeat window measured from the idea's first
    published appearance; ``None`` means evergreen. ``kind`` and
    ``max_gap_days`` are described in :mod:`autonomedia.core.idea_kind`.
    """
    idea_id = str(uuid.uuid4())
    with _db_lock:
        conn = get_pool()
        conn.execute(
            f"""
            INSERT INTO ideas (
                id, topic, base_content, platforms, cooldown_hours,
                lifetime_days, kind, max_gap_days, source_topic_id, type, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'idea', {PENDING_REWRITE!r})
            """,
            (
                idea_id,
                topic,
                base_content,
                json.dumps(platforms),
                cooldown_hours,
                lifetime_days,
                kind,
                max_gap_days,
                source_topic_id,
            ),
        )
        conn.commit()
    return idea_id


def set_idea_policy(
    idea_id: str,
    cooldown_hours: float,
    lifetime_days: float | None,
) -> dict[str, Any] | None:
    """Set one idea's repeat cadence and lifetime window.

    The policy is forward-looking: approved drafts keep their approvals and
    published history is untouched. Returns the updated idea, or ``None`` when
    the idea does not exist.
    """
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE ideas SET cooldown_hours = ?, lifetime_days = ? WHERE id = ?",
            (cooldown_hours, lifetime_days, idea_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_idea(idea_id)


_UNCHANGED: Any = object()


def set_idea_kind(
    idea_id: str,
    kind: str,
    max_gap_days: float | None = _UNCHANGED,
) -> dict[str, Any] | None:
    """Set one idea's kind and, when given, its longest gap (``None`` = setting).

    Forward-looking like the policy: approvals, drafts and history stay.
    Returns the updated idea, or ``None`` when the idea does not exist.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown idea kind {kind!r}; expected one of {KINDS}")
    with _db_lock:
        conn = get_pool()
        if max_gap_days is _UNCHANGED:
            cursor = conn.execute(
                "UPDATE ideas SET kind = ? WHERE id = ?", (kind, idea_id)
            )
        else:
            cursor = conn.execute(
                "UPDATE ideas SET kind = ?, max_gap_days = ? WHERE id = ?",
                (kind, max_gap_days, idea_id),
            )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_idea(idea_id)


def upsert_imported_idea(
    idea_id: str,
    topic: str,
    base_content: str,
    platforms: list[str],
    *,
    idea_type: str,
    batch_id: str,
    link_url: str | None = None,
    hashtags: list[str] | None = None,
    mentions: list[str] | None = None,
    status: str = PENDING_REWRITE,
    cooldown_hours: float = 168.0,
) -> bool:
    """Insert one CSV row under its original id; return True when it is new.

    A repeated import is a no-op: the row keeps its status, approvals and
    drafts, so re-running the exporter never resets editorial state.
    """
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            """
            INSERT INTO ideas (
                id, topic, base_content, platforms, cooldown_hours, type, kind,
                status, source_idea, link_url, batch_id, hashtags, mentions
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (
                idea_id,
                topic,
                base_content,
                json.dumps(platforms),
                cooldown_hours,
                idea_type,
                kind_for_type(idea_type),
                status,
                "csv-import",
                link_url,
                batch_id,
                json.dumps(hashtags or []),
                json.dumps(mentions or []),
            ),
        )
        conn.commit()
        return cursor.rowcount > 0


def get_idea(idea_id: str) -> dict[str, Any] | None:
    """Retrieve idea by ID."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            f"""
            SELECT {COLUMNS_STR}
            FROM ideas
            WHERE id = ?
            """,
            (idea_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return dict(row)


def get_ideas_by_status(
    status: str | None = None,
    *,
    q: str | None = None,
    platform: str | None = None,
    batch_id: str | None = None,
    archived: bool = False,
    limit: int | None = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return ideas with optional filters and per-idea draft coverage.

    Archived ideas are left out; ``archived=True`` lists only them.

    Rows are returned using ``COLUMNS_STR`` so the shape matches
    ``get_idea`` and ``get_ready_ideas``, plus ``draft_platforms``,
    ``draft_count`` and ``latest_draft_at``.
    """
    clauses: list[str] = [
        "i.archived_at IS NOT NULL" if archived else "i.archived_at IS NULL"
    ]
    params: list[Any] = []
    if status is not None:
        clauses.append("i.status = ?")
        params.append(status)
    if q:
        needle = f"%{q}%"
        clauses.append("(i.topic LIKE ? OR i.base_content LIKE ? OR i.id LIKE ?)")
        params.extend([needle, needle, needle])
    if platform:
        clauses.append("instr(i.platforms, ?) > 0")
        params.append(f'"{platform}"')
    if batch_id:
        clauses.append("i.batch_id = ?")
        params.append(batch_id)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(0, min(limit, 500)) if limit is not None else None
    limit_sql = (
        f" LIMIT {safe_limit} OFFSET {max(0, offset)}" if safe_limit is not None else ""
    )
    sql = f"""
        SELECT i.*,
               (SELECT COUNT(DISTINCT c.platform) FROM contents c
                WHERE c.idea_id = i.id) AS draft_platforms,
               (SELECT COUNT(*) FROM contents c
                WHERE c.idea_id = i.id) AS draft_count,
               (SELECT MAX(c.created_at) FROM contents c
                WHERE c.idea_id = i.id) AS latest_draft_at
        FROM ideas i
        {where}
        -- Creation order: a row never moves because a draft was written.
        ORDER BY i.created_at DESC, i.id DESC
        {limit_sql}
    """
    with _db_lock:
        rows = get_pool().execute(sql, params).fetchall()
        return [dict(row) for row in rows]


def idea_summary() -> dict[str, int]:
    """Counts the Ideas and Contents headers show.

    ``needs_review`` is the operator review queue, ``drafts`` every stored
    spec row, and ``approved`` every draft that carries an approval.
    """
    with _db_lock:
        row = (
            get_pool()
            .execute(
                """
            SELECT
                (SELECT COUNT(*) FROM ideas
                 WHERE status = ? AND archived_at IS NULL) AS needs_review,
                (SELECT COUNT(*) FROM contents) AS drafts,
                (SELECT COUNT(*) FROM contents
                 WHERE approved_at IS NOT NULL) AS approved
            """,
                (NEEDS_REVIEW,),
            )
            .fetchone()
        )
    return dict(row) if row else {"needs_review": 0, "drafts": 0, "approved": 0}


def update_idea_status(
    idea_id: str, status: str, verification_status: dict[str, Any] | None = None
) -> None:
    """Update idea status and optionally verification_status."""
    with _db_lock:
        conn = get_pool()
        if verification_status is not None:
            conn.execute(
                """
                UPDATE ideas
                SET status = ?, verification_status = ?
                WHERE id = ?
                """,
                (status, json.dumps(verification_status), idea_id),
            )
        else:
            conn.execute(
                """
                UPDATE ideas
                SET status = ?
                WHERE id = ?
                """,
                (status, idea_id),
            )
        conn.commit()


def set_verification(idea_id: str, platform: str, verified: bool) -> None:
    """Set verification status for a platform."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "SELECT verification_status FROM ideas WHERE id = ?", (idea_id,)
        )
        row = cursor.fetchone()
        if not row:
            return

        v_status = json.loads(row["verification_status"] or "{}")
        v_status[platform] = {"verified": verified}

        conn.execute(
            """
            UPDATE ideas
            SET verification_status = ?
            WHERE id = ?
            """,
            (json.dumps(v_status), idea_id),
        )
        conn.commit()


def approve_idea(
    idea_id: str, platform: str, verified: bool = True
) -> dict[str, Any] | None:
    """Approve or revoke a platform and keep the idea status truthful.

    Any verified platform makes the idea schedulable; clearing every verified
    platform returns it to the rewrite queue. Returns the updated row, or
    ``None`` when the idea does not exist. Raises ``ValueError`` when
    ``platform`` is not one of the idea's target platforms.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT platforms, verification_status FROM ideas WHERE id = ?",
            (idea_id,),
        ).fetchone()
        if not row:
            return None

        targeted = json.loads(row["platforms"] or "[]")
        if platform not in targeted:
            raise ValueError(f"platform {platform!r} is not targeted by idea {idea_id}")

        v_status = json.loads(row["verification_status"] or "{}")
        v_status[platform] = {"verified": verified}
        status = (
            READY_TO_POST
            if _verified_platforms(json.dumps(v_status))
            else PENDING_REWRITE
        )
        # ``approved_at`` is the publish gate; revoking the last verified
        # platform clears it so nothing can return to the queue approved.
        if verified:
            # Keep the first approval time: re-approving is idempotent.
            approved_at = (
                conn.execute(
                    "SELECT approved_at FROM ideas WHERE id = ?", (idea_id,)
                ).fetchone()["approved_at"]
                or datetime.now(UTC).isoformat()
            )
        elif status == PENDING_REWRITE:
            approved_at = None
        else:
            approved_at = conn.execute(
                "SELECT approved_at FROM ideas WHERE id = ?", (idea_id,)
            ).fetchone()["approved_at"]

        conn.execute(
            "UPDATE ideas SET verification_status = ?, status = ?, approved_at = ? "
            "WHERE id = ?",
            (json.dumps(v_status), status, approved_at, idea_id),
        )
        conn.commit()
        updated = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        return dict(updated) if updated else None


def add_idea_platform(idea_id: str, platform: str) -> dict[str, Any] | None:
    """Add a platform to an idea's targets without approving it.

    Idempotent: adding an existing target is a no-op. Returns the updated row,
    or ``None`` when the idea does not exist. The caller owns draft generation;
    keeping this write separate means a failed rewrite leaves a target with no
    draft, which the publishing control can retry instead of silently approving
    an empty post.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT platforms FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        if not row:
            return None

        targeted = json.loads(row["platforms"] or "[]")
        if platform not in targeted:
            targeted.append(platform)
            conn.execute(
                "UPDATE ideas SET platforms = ? WHERE id = ?",
                (json.dumps(targeted), idea_id),
            )
            conn.commit()
        updated = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        return dict(updated) if updated else None


def remove_idea_platform(idea_id: str, platform: str) -> dict[str, Any] | None:
    """Drop a platform target and revoke its pending publishing permission.

    Idempotent. The draft row stays stored, but its approval and pause are
    cleared so re-adding the target later cannot resurrect publishing without
    a fresh operator approval. The idea status is re-derived in the same
    transaction.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT platforms FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        if not row:
            return None

        targeted = json.loads(row["platforms"] or "[]")
        if platform in targeted:
            targeted.remove(platform)
            conn.execute(
                "UPDATE ideas SET platforms = ? WHERE id = ?",
                (json.dumps(targeted), idea_id),
            )
            conn.execute(
                "UPDATE contents SET approved_at = NULL, paused_at = NULL "
                "WHERE idea_id = ? AND platform = ? AND approved_at IS NOT NULL",
                (idea_id, platform),
            )
            _sync_idea_status(conn, idea_id)
            conn.commit()
        updated = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        return dict(updated) if updated else None


def archive_idea(idea_id: str) -> dict[str, Any] | None:
    """Archive one idea instead of deleting it (plan D9).

    Its drafts and posting history stay whole; it leaves the Ideas list and
    the queue, and every draft of it reads ``archived``. Archiving twice keeps
    the first time. Returns the idea, or ``None`` when it is unknown.
    """
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE ideas SET archived_at = COALESCE(archived_at, CURRENT_TIMESTAMP) "
            "WHERE id = ?",
            (idea_id,),
        )
        if cursor.rowcount == 0:
            return None
        _event(conn, "idea.archived", idea_id=idea_id)
        conn.commit()
    return get_idea(idea_id)


def edit_idea(
    idea_id: str,
    *,
    topic: str | None = None,
    base_content: str | None = None,
) -> tuple[dict[str, Any], list[str]] | None:
    """Change an idea's topic and/or base content; ``None`` leaves a field.

    Forward-looking like the policy: stored drafts keep their text and
    approvals until the operator redrafts them, and history is untouched.
    Returns ``(idea, changed field names)``, or ``None`` when it is unknown.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT topic, base_content FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        if row is None:
            return None
        wanted = {"topic": topic, "base_content": base_content}
        changed = [
            name
            for name, value in wanted.items()
            if value is not None and value != (row[name] or "")
        ]
        if changed:
            assignments = ", ".join(f"{name} = ?" for name in changed)
            conn.execute(
                f"UPDATE ideas SET {assignments} WHERE id = ?",
                (*(wanted[name] for name in changed), idea_id),
            )
            _event(conn, "idea.edited", idea_id=idea_id, fields=changed)
            conn.commit()
    idea = get_idea(idea_id)
    assert idea is not None
    return idea, changed


def unarchive_idea(idea_id: str) -> dict[str, Any] | None:
    """Bring an archived idea back; its drafts keep their approvals."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE ideas SET archived_at = NULL WHERE id = ?", (idea_id,)
        )
        if cursor.rowcount == 0:
            return None
        _event(conn, "idea.unarchived", idea_id=idea_id)
        conn.commit()
    return get_idea(idea_id)


def _sync_idea_status(conn: sqlite3.Connection, idea_id: str) -> None:
    """Keep the idea status aligned with its stored drafts and approvals.

    ``pending_rewrite`` means no draft exists yet, ``needs_review`` means
    drafts await an operator, and ``ready_to_post`` means at least one draft
    is approved or a platform still carries legacy verification. Only
    editorial states are rewritten; publish failures and in-flight attempts
    keep their own status.
    """
    row = conn.execute(
        "SELECT status, verification_status, platforms FROM ideas WHERE id = ?",
        (idea_id,),
    ).fetchone()
    if row is None or row["status"] not in (
        PENDING_REWRITE,
        NEEDS_REVIEW,
        READY_TO_POST,
    ):
        return
    targeted = set(json.loads(row["platforms"] or "[]"))
    approved_platforms = {
        item[0]
        for item in conn.execute(
            "SELECT DISTINCT platform FROM contents "
            "WHERE idea_id = ? AND approved_at IS NOT NULL",
            (idea_id,),
        )
    }
    has_approved = bool(approved_platforms & targeted)
    has_verified = bool(_verified_platforms(row["verification_status"]) & targeted)
    has_drafts = (
        conn.execute(
            "SELECT 1 FROM contents WHERE idea_id = ? LIMIT 1", (idea_id,)
        ).fetchone()
        is not None
    )
    if has_approved or has_verified:
        conn.execute(
            "UPDATE ideas SET status = ?, "
            "approved_at = COALESCE(approved_at, CURRENT_TIMESTAMP) "
            "WHERE id = ?",
            (READY_TO_POST, idea_id),
        )
    else:
        conn.execute(
            "UPDATE ideas SET status = ?, approved_at = NULL WHERE id = ?",
            (NEEDS_REVIEW if has_drafts else PENDING_REWRITE, idea_id),
        )


def set_platform_publish_state(
    idea_id: str, platform: str, enabled: bool
) -> dict[str, Any] | None:
    """Enable or disable publishing for one idea and platform.

    The switch acts on the newest stored draft, because approval is
    content-targeted. Enabling approves that draft and clears its pause;
    disabling revokes approval from every draft of the pair so no older,
    hidden version can still be scheduled. The idea's legacy
    ``verification_status`` map is kept in sync, while its status follows the
    stored approvals.

    Returns ``None`` when the idea does not exist, raises ``LookupError`` when
    there is no draft to approve, and ``ValueError`` when the platform is not
    one of the idea's targets.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT platforms, verification_status FROM ideas WHERE id = ?",
            (idea_id,),
        ).fetchone()
        if not row:
            return None

        targeted = json.loads(row["platforms"] or "[]")
        if platform not in targeted:
            raise ValueError(f"platform {platform!r} is not targeted by idea {idea_id}")

        drafts = conn.execute(
            "SELECT id, spec_id FROM contents WHERE idea_id = ? AND platform = ?",
            (idea_id, platform),
        ).fetchall()
        if not drafts:
            raise LookupError(f"no draft for {platform} on idea {idea_id}")
        latest = max(drafts, key=lambda draft: _spec_number(draft["spec_id"]))
        now = datetime.now(UTC).isoformat()

        if enabled:
            conn.execute(
                "UPDATE contents SET approved_at = COALESCE(approved_at, ?), "
                "paused_at = NULL WHERE id = ?",
                (now, latest["id"]),
            )
            conn.execute(
                "UPDATE contents SET approved_at = NULL "
                "WHERE idea_id = ? AND platform = ? AND id != ?",
                (idea_id, platform, latest["id"]),
            )
        else:
            conn.execute(
                "UPDATE contents SET approved_at = NULL "
                "WHERE idea_id = ? AND platform = ?",
                (idea_id, platform),
            )

        v_status = json.loads(row["verification_status"] or "{}")
        v_status[platform] = {"verified": enabled}
        conn.execute(
            "UPDATE ideas SET verification_status = ? WHERE id = ?",
            (json.dumps(v_status), idea_id),
        )
        _sync_idea_status(conn, idea_id)
        conn.commit()
        idea = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas WHERE id = ?", (idea_id,)
        ).fetchone()
        content = conn.execute(
            f"""
            SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider, c.model,
                   c.body, c.approved_at, c.paused_at, c.created_at,
                   {CONTENT_FACT_COLUMNS}
            FROM contents c WHERE c.id = ?
            """,
            (latest["id"],),
        ).fetchone()
        return {
            "idea": dict(idea) if idea else None,
            "content": dict(content) if content else None,
        }


def get_ready_ideas() -> list[dict[str, Any]]:
    """Get queued ideas that have at least one verified platform."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            f"SELECT {COLUMNS_STR} FROM ideas "
            "WHERE status IN (?, ?) AND archived_at IS NULL",
            (PENDING_REWRITE, READY_TO_POST),
        )
        results = []
        for row in cursor.fetchall():
            idea = dict(row)
            if not _verified_platforms(idea.get("verification_status")):
                continue
            if idea["status"] == PENDING_REWRITE:
                idea["status"] = READY_TO_POST
            results.append(idea)
        return results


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


# --- Pause and halt controls ------------------------------------------------
def pause_idea(idea_id: str) -> dict[str, Any] | None:
    """Pause every content of an idea without deleting it."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE ideas SET paused_at = CURRENT_TIMESTAMP WHERE id = ?",
            (idea_id,),
        )
        conn.commit()
        return get_idea(idea_id)


def resume_idea(idea_id: str) -> dict[str, Any] | None:
    """Resume an idea paused at the idea scope."""
    with _db_lock:
        conn = get_pool()
        conn.execute("UPDATE ideas SET paused_at = NULL WHERE id = ?", (idea_id,))
        conn.commit()
        return get_idea(idea_id)


def pause_platform(platform: str) -> dict[str, Any] | None:
    """Pause one platform on the rail; its contents stay approved."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE connections SET paused_at = CURRENT_TIMESTAMP WHERE platform = ?",
            (platform,),
        )
        conn.commit()
        return get_connection(platform)


def resume_platform(platform: str) -> dict[str, Any] | None:
    """Resume a paused platform."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE connections SET paused_at = NULL WHERE platform = ?",
            (platform,),
        )
        conn.commit()
        return get_connection(platform)


def runtime_flag(name: str) -> str | None:
    """Return one persisted runtime flag value, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT value FROM runtime_flags WHERE name = ?", (name,))
            .fetchone()
        )
        return row["value"] if row else None


def set_runtime_flag(name: str, value: str) -> None:
    """Persist one runtime flag without a settings reload."""
    with _db_lock:
        conn = get_pool()
        _set_runtime_flag(conn, name, value)
        conn.commit()


def delete_runtime_flag(name: str) -> bool:
    """Remove one runtime flag; ``True`` when it existed."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute("DELETE FROM runtime_flags WHERE name = ?", (name,))
        conn.commit()
        return bool(cursor.rowcount)


HALT_PREFIX = "halt:"


def halt_flag(platform: str) -> str:
    """The ``runtime_flags`` name of one platform's halt (decision D6)."""
    return f"{HALT_PREFIX}{platform}"


def halt_platform(platform: str, reason: str) -> None:
    """Stop automated publishing on one platform until the operator clears it."""
    set_runtime_flag(halt_flag(platform), reason)


def platform_halts() -> dict[str, str]:
    """Every halted platform and why."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT name, value FROM runtime_flags WHERE name LIKE ? ORDER BY name",
                (f"{HALT_PREFIX}%",),
            )
            .fetchall()
        )
    return {row["name"][len(HALT_PREFIX) :]: row["value"] for row in rows}


def clear_halt(platform: str | None = None) -> None:
    """Clear one platform's halt, or the global halt when ``platform`` is None."""
    name = "halt" if platform is None else halt_flag(platform)
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute("DELETE FROM runtime_flags WHERE name = ?", (name,))
        if cursor.rowcount:
            _event(conn, "scheduler.resumed", platform=platform)
        conn.commit()


def _set_runtime_flag(conn: sqlite3.Connection, name: str, value: str) -> None:
    if name == "halt" or name.startswith(HALT_PREFIX):
        current = conn.execute(
            "SELECT value FROM runtime_flags WHERE name = ?", (name,)
        ).fetchone()
        if current is None or current[0] != value:
            platform = name[len(HALT_PREFIX) :] if name != "halt" else None
            _event(conn, "scheduler.halted", platform=platform, reason=value)
    conn.execute(
        """
        INSERT INTO runtime_flags (name, value, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(name) DO UPDATE SET
            value = excluded.value, updated_at = excluded.updated_at
        """,
        (name, value),
    )


# --- Settings: operator-tunable values, validated by core.config.registry ---
def read_settings() -> dict[str, str]:
    """Every saved setting as raw JSON text; empty before the first migration."""
    with _db_lock:
        try:
            rows = get_pool().execute("SELECT key, value FROM settings").fetchall()
        except sqlite3.OperationalError:  # table not created yet
            return {}
    return {row["key"]: row["value"] for row in rows}


def read_setting(key: str) -> str | None:
    """One saved setting as raw JSON text, or ``None`` when not saved."""
    with _db_lock:
        try:
            row = (
                get_pool()
                .execute("SELECT value FROM settings WHERE key = ?", (key,))
                .fetchone()
            )
        except sqlite3.OperationalError:  # table not created yet
            return None
    return None if row is None else str(row["value"])


def write_settings(values: dict[str, str]) -> None:
    """Upsert several settings in one transaction."""
    with _db_lock:
        conn = get_pool()
        with conn:
            conn.executemany(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value, updated_at = excluded.updated_at
                """,
                list(values.items()),
            )


def delete_setting(key: str) -> None:
    with _db_lock:
        conn = get_pool()
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        conn.commit()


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


# --- Connections: the session-plane roster ----------------------------------
# ``status`` is a cache of the last derived value; the authoritative status is
# derived from ``<profile>/session.json`` by ``browser.session`` on every read.
def upsert_connection(
    platform: str,
    profile_path: str,
    status: str = "uninitialized",
    last_check: str | None = None,
) -> None:
    """Create or update one platform's connection record."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            """
            INSERT INTO connections (platform, profile_path, status, last_check)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(platform) DO UPDATE SET
                profile_path = excluded.profile_path,
                status = excluded.status,
                last_check = excluded.last_check
            """,
            (platform, profile_path, status, last_check),
        )
        conn.commit()


def get_connection(platform: str) -> dict[str, Any] | None:
    """Return one platform's connection record, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT platform, profile_path, status, last_check, paused_at "
                "FROM connections WHERE platform = ?",
                (platform,),
            )
            .fetchone()
        )
        return dict(row) if row else None


def list_connections() -> list[dict[str, Any]]:
    """Return every connection record ordered by platform."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT platform, profile_path, status, last_check, paused_at "
                "FROM connections ORDER BY platform"
            )
            .fetchall()
        )
        return [dict(row) for row in rows]


def delete_connection(platform: str) -> None:
    """Forget one platform's connection record."""
    with _db_lock:
        conn = get_pool()
        conn.execute("DELETE FROM connections WHERE platform = ?", (platform,))
        conn.commit()


# --- Contents: one draft per idea, platform and spec ------------------------
def _spec_number(spec_id: str) -> int:
    """Return the integer part of a ``v<N>`` spec id (0 when unparsable)."""
    digits = spec_id[1:] if spec_id.startswith("v") else spec_id
    return int(digits) if digits.isdigit() else 0


def _newest_live(conn: sqlite3.Connection, idea_id: str, platform: str) -> str | None:
    """The newest row of a pair that no later row replaces."""
    row = conn.execute(
        """
        SELECT c.id FROM contents c
        WHERE c.idea_id = ? AND c.platform = ?
          AND NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
        ORDER BY CAST(SUBSTR(c.spec_id, 2) AS INTEGER) DESC LIMIT 1
        """,
        (idea_id, platform),
    ).fetchone()
    return str(row["id"]) if row else None


def save_content(
    idea_id: str,
    platform: str,
    body: str,
    spec_id: str | None = None,
    provider: str = "template",
    model: str = "v1",
    *,
    replaces: str | None = None,
    new_line: bool = False,
) -> dict[str, Any]:
    """Append one draft row and return it.

    Rows are never mutated: a new row gets the next ``v<N>`` for that idea and
    platform, so every draft stays traceable. An edit continues one variant's
    line: it ``replaces`` that row (by default the pair's newest live row) and
    revokes that row's approval and pause, because the operator approved
    different text. Other live variants keep theirs. ``new_line`` starts a
    variant that replaces nothing and revokes nothing: a reserve rewrite.
    """
    with _db_lock:
        conn = get_pool()
        if new_line:
            replaces = None
        elif replaces is None:
            replaces = _newest_live(conn, idea_id, platform)
        elif (
            conn.execute(
                "SELECT 1 FROM contents WHERE id = ? AND idea_id = ? AND platform = ?",
                (replaces, idea_id, platform),
            ).fetchone()
            is None
        ):
            raise ValueError(f"{replaces} is not a draft of {idea_id} on {platform}")
        replaced = replaces is not None
        if spec_id is None:
            numbers = [
                _spec_number(row["spec_id"])
                for row in conn.execute(
                    "SELECT spec_id FROM contents WHERE idea_id = ? AND platform = ?",
                    (idea_id, platform),
                ).fetchall()
            ]
            spec_id = f"v{max(numbers, default=0) + 1}"
        content_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO contents (
                id, idea_id, platform, spec_id, provider, model, body, replaces
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (content_id, idea_id, platform, spec_id, provider, model, body, replaces),
        )
        if replaced:
            # The whole line the edit continues loses approval: every row of
            # it carried different text. Other variants' lines keep theirs.
            conn.execute(
                """
                WITH RECURSIVE line(id) AS (
                    SELECT ?
                    UNION
                    SELECT c.replaces FROM contents c JOIN line ON c.id = line.id
                    WHERE c.replaces IS NOT NULL
                )
                UPDATE contents SET approved_at = NULL, paused_at = NULL
                WHERE id IN (SELECT id FROM line)
                """,
                (replaces,),
            )
            row = conn.execute(
                "SELECT verification_status FROM ideas WHERE id = ?", (idea_id,)
            ).fetchone()
            verified = json.loads((row["verification_status"] if row else None) or "{}")
            if platform in verified:
                verified[platform]["verified"] = False
                conn.execute(
                    "UPDATE ideas SET verification_status = ? WHERE id = ?",
                    (json.dumps(verified), idea_id),
                )
        _sync_idea_status(conn, idea_id)
        conn.commit()
        return {
            "id": content_id,
            "idea_id": idea_id,
            "platform": platform,
            "spec_id": spec_id,
            "provider": provider,
            "model": model,
            "body": body,
            "approved_at": None,
            "paused_at": None,
        }


def get_contents(idea_id: str) -> list[dict[str, Any]]:
    """Return every draft for an idea, oldest spec first, with state facts."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                f"""
            SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider, c.model,
                   c.body, c.approved_at, c.paused_at, c.created_at,
                   {CONTENT_FACT_COLUMNS}
            FROM contents c WHERE c.idea_id = ?
            """,
                (idea_id,),
            )
            .fetchall()
        )
    return sorted(
        ({**dict(row), "is_latest": bool(row["is_latest"])} for row in rows),
        key=lambda row: (row["platform"], _spec_number(row["spec_id"])),
    )


def list_contents(
    *,
    latest_only: bool = False,
    q: str | None = None,
    platform: str | None = None,
    limit: int | None = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return drafts for the Contents page.

    Rows carry the facts ``content_state()`` reads; the state itself, and any
    filter on it, is applied by ``autonomedia.lifecycle``. ``latest_only``
    keeps the live rows: those no later row replaces.
    """
    inner: list[str] = []
    params: list[Any] = []
    if q:
        needle = f"%{q}%"
        inner.append("(c.body LIKE ? OR i.topic LIKE ? OR c.idea_id LIKE ?)")
        params.extend([needle, needle, needle])
    if platform:
        inner.append("c.platform = ?")
        params.append(platform)
    inner_where = f"WHERE {' AND '.join(inner)}" if inner else ""

    outer: list[str] = []
    if latest_only:
        outer.append("is_latest")
    outer_where = f"WHERE {' AND '.join(outer)}" if outer else ""

    safe_limit = max(0, min(limit, 500)) if limit is not None else None
    limit_sql = (
        f" LIMIT {safe_limit} OFFSET {max(0, offset)}" if safe_limit is not None else ""
    )
    sql = f"""
        WITH ranked AS (
            SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider,
                   c.model, c.body, c.approved_at, c.paused_at, c.created_at,
                   i.topic AS idea_topic,
                   {CONTENT_FACT_COLUMNS},
                   ROW_NUMBER() OVER (
                       PARTITION BY c.idea_id, c.platform
                       ORDER BY CAST(SUBSTR(c.spec_id, 2) AS INTEGER) DESC
                   ) AS rank
            FROM contents c
            LEFT JOIN ideas i ON i.id = c.idea_id
            {inner_where}
        )
        SELECT id, idea_id, idea_topic, platform, spec_id, provider, model,
               body, approved_at, paused_at, created_at, {CONTENT_FACT_NAMES}
        FROM ranked
        {outer_where}
        ORDER BY idea_topic COLLATE NOCASE, platform, rank DESC
        {limit_sql}
    """
    with _db_lock:
        rows = get_pool().execute(sql, params).fetchall()
        return [{**dict(row), "is_latest": bool(row["is_latest"])} for row in rows]


def latest_contents_for_ideas(
    idea_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """Return the newest live draft per idea and platform for a batch of ideas."""
    if not idea_ids:
        return {}
    placeholders = ",".join("?" for _ in idea_ids)
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                f"""
            WITH ranked AS (
                SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider,
                       c.model, c.body, c.approved_at, c.paused_at, c.created_at,
                       {CONTENT_FACT_COLUMNS},
                       ROW_NUMBER() OVER (
                           PARTITION BY c.idea_id, c.platform
                           ORDER BY CAST(SUBSTR(c.spec_id, 2) AS INTEGER) DESC
                       ) AS rank
                FROM contents c
                WHERE c.idea_id IN ({placeholders})
                  AND NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
            )
            SELECT id, idea_id, platform, spec_id, provider, model, body,
                   approved_at, paused_at, created_at, {CONTENT_FACT_NAMES}
            FROM ranked
            WHERE rank = 1
            ORDER BY idea_id, platform
            """,
                idea_ids,
            )
            .fetchall()
        )
    result: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        result.setdefault(row["idea_id"], []).append(dict(row))
    return result


def latest_content(idea_id: str, platform: str) -> dict[str, Any] | None:
    """Return the newest draft for one idea and platform."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT id, idea_id, platform, spec_id, provider, model, body,
                   approved_at, paused_at, created_at
            FROM contents WHERE idea_id = ? AND platform = ?
            """,
                (idea_id, platform),
            )
            .fetchall()
        )
        if not rows:
            return None
        return max(
            (dict(row) for row in rows),
            key=lambda row: _spec_number(row["spec_id"]),
        )


def get_content(content_id: str) -> dict[str, Any] | None:
    """Return one draft row with its state facts, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                f"""
            SELECT c.id, c.idea_id, c.platform, c.spec_id, c.provider, c.model,
                   c.body, c.approved_at, c.paused_at, c.created_at,
                   {CONTENT_FACT_COLUMNS}
            FROM contents c WHERE c.id = ?
            """,
                (content_id,),
            )
            .fetchone()
        )
        if row is None:
            return None
        return {**dict(row), "is_latest": bool(row["is_latest"])}


def approve_content(content_id: str) -> dict[str, Any] | None:
    """Approve exactly one draft row; return ``None`` when it does not exist.

    Approval is the publishing gate from M21 onward: it names the row, not the
    idea, so later text cannot inherit it.
    """
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE contents SET approved_at = CURRENT_TIMESTAMP, paused_at = NULL, "
            "rejected_at = NULL WHERE id = ?",
            (content_id,),
        )
        if cursor.rowcount == 0:
            conn.commit()
            return None
        row = conn.execute(
            """
            SELECT id, idea_id, platform, spec_id, provider, model, body,
                   approved_at, paused_at, created_at
            FROM contents WHERE id = ?
            """,
            (content_id,),
        ).fetchone()
        if row is not None:
            _sync_idea_status(conn, row["idea_id"])
        conn.commit()
        return dict(row) if row else None


class ContentNotRejectable(ValueError):
    """A posted draft is history, not a candidate: it cannot be rejected."""


def reject_content(content_id: str) -> dict[str, Any] | None:
    """Reject one draft in review (P4.3): kept, never posted, out of the reserve.

    It loses any approval and reads ``archived``; the reserve writes a fresh
    variant in its place. Approving it later undoes the rejection. A draft
    with a published post refuses. Returns the row, or ``None`` when unknown.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT idea_id, platform, EXISTS (SELECT 1 FROM post_history p "
            "WHERE p.content_id = c.id AND p.status = 'published') AS published "
            "FROM contents c WHERE c.id = ?",
            (content_id,),
        ).fetchone()
        if row is None:
            return None
        if row["published"]:
            raise ContentNotRejectable(f"{content_id} was published; it is history")
        conn.execute(
            "UPDATE contents SET approved_at = NULL, paused_at = NULL, "
            "rejected_at = COALESCE(rejected_at, CURRENT_TIMESTAMP) WHERE id = ?",
            (content_id,),
        )
        _event(
            conn,
            "content.rejected",
            platform=row["platform"],
            idea_id=row["idea_id"],
            content_id=content_id,
        )
        _sync_idea_status(conn, row["idea_id"])
        conn.commit()
    return get_content(content_id)


def approve_latest_contents_for_idea(idea_id: str) -> dict[str, Any]:
    """Approve the newest draft per platform for one idea.

    Operator-edited rows are skipped: a bulk click must never approve text the
    operator changed after generation. Those rows stay drafts until approved
    one by one.
    """
    with _db_lock:
        conn = get_pool()
        rows = conn.execute(
            """
            WITH ranked AS (
                SELECT id, platform, spec_id, provider, model, body, approved_at,
                       paused_at, created_at,
                       ROW_NUMBER() OVER (
                           PARTITION BY platform
                           ORDER BY CAST(SUBSTR(spec_id, 2) AS INTEGER) DESC
                       ) AS rank
                FROM contents
                WHERE idea_id = ?
            )
            SELECT id, platform, spec_id, provider, model, body, approved_at,
                   paused_at, created_at
            FROM ranked
            WHERE rank = 1
            ORDER BY platform
            """,
            (idea_id,),
        ).fetchall()
        approved: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            if item["provider"] == "operator":
                skipped.append(item)
                continue
            conn.execute(
                "UPDATE contents SET approved_at = CURRENT_TIMESTAMP, "
                "paused_at = NULL WHERE id = ?",
                (item["id"],),
            )
            approved.append(item)
        _sync_idea_status(conn, idea_id)
        conn.commit()
    return {"approved": approved, "skipped": skipped}


def pause_content(content_id: str) -> dict[str, Any] | None:
    """Pause an approved draft; ``ValueError`` when it is not approved."""
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT approved_at FROM contents WHERE id = ?", (content_id,)
        ).fetchone()
        if row is None:
            return None
        if row["approved_at"] is None:
            raise ValueError("content must be approved before it can be paused")
        conn.execute(
            "UPDATE contents SET paused_at = CURRENT_TIMESTAMP WHERE id = ?",
            (content_id,),
        )
        conn.commit()
        return get_content(content_id)


def resume_content(content_id: str) -> dict[str, Any] | None:
    """Resume a paused draft; ``ValueError`` when it is not approved."""
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT approved_at FROM contents WHERE id = ?", (content_id,)
        ).fetchone()
        if row is None:
            return None
        if row["approved_at"] is None:
            raise ValueError("content must be approved before it can be resumed")
        conn.execute("UPDATE contents SET paused_at = NULL WHERE id = ?", (content_id,))
        conn.commit()
        return get_content(content_id)


def recent_failed_attempts(content_id: str, *, since: datetime) -> int:
    """Count failed publish attempts for one content since an injected time."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                """
            SELECT COUNT(*) FROM post_history
            WHERE content_id = ? AND status = ?
              AND julianday(created_at) >= julianday(?)
            """,
                (content_id, FAILED, since.isoformat()),
            )
            .fetchone()
        )
        return int(row[0]) if row else 0


def schedule_snapshot(now: datetime | None = None) -> dict[str, Any]:
    """Return one consistent read of the pacing inputs.

    Approved contents carry their two pause scopes, their own published count
    (a published variant is spent) and their idea × platform published count
    and last publish (repeat pacing); recent publishes (72h) carry the idea
    link for the link window and the timestamps for the platform/global gaps.
    The clock is
    injected so schedule decisions are testable.
    """
    current = now or datetime.now(UTC)
    horizon_hours = max(72.0, settings.sched_link_window_hours)
    cutoff = (current - timedelta(hours=horizon_hours)).isoformat()
    with _db_lock:
        conn = get_pool()
        contents = [
            dict(row)
            for row in conn.execute(
                """
                SELECT c.id, c.idea_id, c.platform, c.spec_id, c.body,
                       c.approved_at, c.paused_at, i.topic AS idea_topic,
                       i.link_url, i.cooldown_hours, i.lifetime_days,
                       i.kind AS idea_kind, i.max_gap_days,
                       i.paused_at AS idea_paused_at,
                       conn.paused_at AS platform_paused_at,
                       fp.first_published_at AS idea_first_published_at,
                       (SELECT COUNT(*) FROM post_history p
                        WHERE p.content_id = c.id AND p.status = 'published')
                           AS published_count,
                       (SELECT MAX(p.last_posted_at) FROM post_history p
                        WHERE p.content_id = c.id AND p.status = 'published')
                           AS last_published_at,
                       (SELECT p.published_url FROM post_history p
                        WHERE p.content_id = c.id AND p.status = 'published'
                        ORDER BY p.id DESC LIMIT 1) AS last_published_url,
                       (SELECT p.status FROM post_history p
                        WHERE p.content_id = c.id ORDER BY p.id DESC LIMIT 1)
                           AS last_attempt_status,
                       (SELECT COUNT(*) FROM post_history p
                        WHERE p.idea_id = c.idea_id AND p.platform = c.platform
                          AND p.status = 'published') AS pair_published_count,
                       (SELECT MAX(p.last_posted_at) FROM post_history p
                        WHERE p.idea_id = c.idea_id AND p.platform = c.platform
                          AND p.status = 'published') AS pair_last_published_at
                FROM contents c
                JOIN ideas i ON i.id = c.idea_id
                LEFT JOIN connections conn ON conn.platform = c.platform
                LEFT JOIN (
                    SELECT idea_id, MIN(last_posted_at) AS first_published_at
                    FROM post_history
                    WHERE status = 'published' AND last_posted_at IS NOT NULL
                    GROUP BY idea_id
                ) fp ON fp.idea_id = c.idea_id
                WHERE c.approved_at IS NOT NULL
                  AND i.archived_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
                  AND c.rejected_at IS NULL
                  AND EXISTS (
                      SELECT 1 FROM json_each(i.platforms) AS t
                      WHERE t.value = c.platform
                  )
                ORDER BY c.platform, c.idea_id, c.spec_id
                """
            ).fetchall()
        ]
        publishes = [
            dict(row)
            for row in conn.execute(
                """
                SELECT p.id, p.content_id, p.idea_id, p.platform,
                       p.last_posted_at, p.published_url, i.link_url
                FROM post_history p
                LEFT JOIN ideas i ON i.id = p.idea_id
                WHERE p.status = 'published'
                  AND p.last_posted_at IS NOT NULL
                  AND julianday(p.last_posted_at) >= julianday(?)
                ORDER BY p.last_posted_at DESC
                """,
                (cutoff,),
            ).fetchall()
        ]
        review_count = conn.execute(
            "SELECT COUNT(*) FROM ideas WHERE status = ?", (NEEDS_REVIEW,)
        ).fetchone()[0]
    return {
        "now": current.isoformat(),
        "contents": contents,
        "publishes": publishes,
        "counts": {"review": int(review_count), "approved": len(contents)},
    }


# --- Brands: one handle per platform, rendered into drafts -------------------
def _canonical_hashtag(value: str) -> str:
    """Strip a hashtag to letters, digits and underscores."""
    return "".join(char for char in value if char.isalnum() or char == "_")


def brand_hashtag(display_name: str, key: str = "") -> str:
    """Derive the baseline hashtag from a brand's display name."""
    if not display_name:
        display_name = key
    tag = _canonical_hashtag(display_name)
    if not tag:
        tag = _canonical_hashtag(key)
    return f"#{tag}" if tag else ""


def normalize_brand_hashtag(value: str | None, display_name: str, key: str = "") -> str:
    """Canonicalize an operator-supplied hashtag, deriving it when blank."""
    raw = (value or "").strip().lstrip("#")
    tag = _canonical_hashtag(raw)
    if tag:
        return f"#{tag}"
    return brand_hashtag(display_name, key)


def _brand_is_stale(checked_at: Any) -> bool:
    """True when the handle was never checked or the check has aged out."""
    if not checked_at:
        return True
    text = str(checked_at).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return True
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return datetime.now(UTC) - moment > timedelta(days=settings.brand_stale_days)


def _group_brands(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Fold one LEFT JOIN row per handle into one brand record per key."""
    brands: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = row["key"]
        brand = brands.get(key)
        if brand is None:
            brand = brands[key] = {
                "key": key,
                "display_name": row["display_name"],
                "hashtag": row["hashtag"] or brand_hashtag(row["display_name"], key),
                "checked_at": row["checked_at"],
                "archived_at": row["archived_at"],
                "stale": _brand_is_stale(row["checked_at"]),
                "handles": {},
            }
        if row["platform"]:
            brand["handles"][row["platform"]] = {
                "username": row["username"],
                "profile_url": row["profile_url"],
            }
    return list(brands.values())


def _brand_select(where: str) -> str:
    return f"""
        SELECT b.key, b.display_name, b.hashtag, b.checked_at, b.archived_at,
               h.platform, h.username, h.profile_url
        FROM brands b
        LEFT JOIN brand_handles h ON h.brand_key = b.key
        {where}
        ORDER BY b.key COLLATE NOCASE, h.platform
    """


def list_brands(include_archived: bool = False) -> list[dict[str, Any]]:
    """Return brands with their handles; archived rows are opt-in."""
    where = "" if include_archived else "WHERE b.archived_at IS NULL"
    with _db_lock:
        rows = get_pool().execute(_brand_select(where)).fetchall()
    return _group_brands(rows)


def get_brand(key: str) -> dict[str, Any] | None:
    """Return one brand by key (case-insensitive), archived or not."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(_brand_select("WHERE b.key = ? COLLATE NOCASE"), (key,))
            .fetchall()
        )
    brands = _group_brands(rows)
    return brands[0] if brands else None


def create_brand(
    key: str,
    display_name: str | None = None,
    hashtag: str | None = None,
) -> dict[str, Any] | None:
    """Create a brand; ``None`` when the key already exists.

    The baseline hashtag is stored once; blank derives it from the display name.
    """
    key = key.strip()
    if not key:
        return None
    display = (display_name or key).strip() or key
    tag = normalize_brand_hashtag(hashtag, display, key)
    with _db_lock:
        conn = get_pool()
        taken = conn.execute(
            "SELECT 1 FROM brands WHERE key = ? COLLATE NOCASE", (key,)
        ).fetchone()
        if taken:
            return None
        conn.execute(
            "INSERT INTO brands (key, display_name, hashtag) VALUES (?, ?, ?)",
            (key, display, tag),
        )
        conn.commit()
    return get_brand(key)


def update_brand(
    key: str,
    display_name: str | None = None,
    hashtag: str | None = None,
) -> dict[str, Any] | None:
    """Rename a brand and/or set its baseline hashtag, keeping its key.

    Omitting a field keeps the stored value. An empty hashtag derives a new one
    from the resulting display name.
    """
    brand = get_brand(key)
    if brand is None:
        return None
    display = (
        brand["display_name"]
        if display_name is None
        else (display_name.strip() or brand["display_name"])
    )
    tag = (
        brand["hashtag"]
        if hashtag is None
        else normalize_brand_hashtag(hashtag, display, brand["key"])
    )
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE brands SET display_name = ?, hashtag = ? "
            "WHERE key = ? COLLATE NOCASE",
            (display, tag, brand["key"]),
        )
        conn.commit()
    return get_brand(key)


def set_brand_handle(
    key: str,
    platform: str,
    username: str,
    profile_url: str | None = None,
) -> dict[str, Any] | None:
    """Insert or replace one platform handle; ``None`` for an unknown brand.

    A write that omits ``profile_url`` keeps the stored one: the handle editor
    only sends usernames, and a username edit must not wipe an operator-supplied
    profile link.
    """
    brand = get_brand(key)
    if brand is None:
        return None
    normalized, derived_url = split_handle(platform, username)
    stored_url = (profile_url or "").strip() or derived_url
    with _db_lock:
        conn = get_pool()
        conn.execute(
            """
            INSERT INTO brand_handles (brand_key, platform, username, profile_url)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(brand_key, platform) DO UPDATE SET
                username = excluded.username,
                profile_url = COALESCE(excluded.profile_url, brand_handles.profile_url)
            """,
            (brand["key"], platform, normalized, stored_url),
        )
        conn.commit()
    return get_brand(key)


def add_brand_handle(
    key: str,
    platform: str,
    username: str,
    profile_url: str | None = None,
) -> bool:
    """Insert a handle only when absent; returns whether a row was written."""
    brand = get_brand(key)
    if brand is None:
        return False
    normalized, derived_url = split_handle(platform, username)
    stored_url = (profile_url or "").strip() or derived_url
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "INSERT OR IGNORE INTO brand_handles "
            "(brand_key, platform, username, profile_url) VALUES (?, ?, ?, ?)",
            (brand["key"], platform, normalized, stored_url),
        )
        conn.commit()
        return cursor.rowcount > 0


def touch_brand(key: str) -> dict[str, Any] | None:
    """Record an operator's manual handle check without scraping anything."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE brands SET checked_at = CURRENT_TIMESTAMP "
            "WHERE key = ? COLLATE NOCASE",
            (key,),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_brand(key)


def archive_brand(key: str, archived: bool = True) -> dict[str, Any] | None:
    """Archive or restore a brand; drafts keep their already-rendered text."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE brands SET archived_at = "
            "CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END "
            "WHERE key = ? COLLATE NOCASE",
            (1 if archived else 0, key),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_brand(key)


def brand_index() -> dict[str, dict[str, Any]]:
    """Return ``{casefolded key: {key, display_name, handles}}``.

    One query loads every brand and handle so token resolution does not issue
    a query per token. A brand with no handles is present with an empty map,
    which lets the resolver tell "unknown key" from "no handle on this
    platform".
    """
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT b.key, b.display_name, b.hashtag, h.platform, h.username
            FROM brands b
            LEFT JOIN brand_handles h ON h.brand_key = b.key
            ORDER BY b.key COLLATE NOCASE, h.platform
            """
            )
            .fetchall()
        )
    index: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = index.setdefault(
            row["key"].casefold(),
            {
                "key": row["key"],
                "display_name": row["display_name"],
                "hashtag": row["hashtag"]
                or brand_hashtag(row["display_name"], row["key"]),
                "handles": {},
            },
        )
        if row["platform"]:
            entry["handles"][row["platform"]] = canonical_handle(
                row["platform"], row["username"]
            )
    return index


def brand_coverage() -> list[dict[str, Any]]:
    """Report active brands missing a handle on a connectable platform."""
    return [
        {
            "key": brand["key"],
            "missing": [
                platform
                for platform in CONNECTABLE_PLATFORMS
                if platform not in brand["handles"]
            ],
        }
        for brand in list_brands()
    ]


def get_content_variants(idea_id: str, platform: str) -> list[dict[str, Any]]:
    """Every stored draft for one idea and platform, newest spec first."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT id, idea_id, platform, spec_id, provider, model, body,
                   approved_at, paused_at, created_at
            FROM contents
            WHERE idea_id = ? AND platform = ?
            ORDER BY CAST(SUBSTR(spec_id, 2) AS INTEGER) DESC
            """,
                (idea_id, platform),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


# --- Async façade wrapper ---------------------------------------------------
# Callers that `await` these (scheduler.py, tests) get a coroutine; callers
# that do not (run_manual.py) can call the sync originals above directly.
def _to_async[**P, R](fn: Callable[P, R]) -> Callable[P, Awaitable[R]]:
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        return fn(*args, **kwargs)

    wrapper.__name__ = getattr(fn, "__name__", "wrapper")
    wrapper.__doc__ = getattr(fn, "__doc__", None)
    return wrapper


async_store_idea = _to_async(store_idea)
async_get_idea = _to_async(get_idea)
async_update_idea_status = _to_async(update_idea_status)
async_set_verification = _to_async(set_verification)
async_set_idea_policy = _to_async(set_idea_policy)
async_set_idea_kind = _to_async(set_idea_kind)
async_approve_idea = _to_async(approve_idea)
async_add_idea_platform = _to_async(add_idea_platform)
async_remove_idea_platform = _to_async(remove_idea_platform)
async_archive_idea = _to_async(archive_idea)
async_unarchive_idea = _to_async(unarchive_idea)
async_edit_idea = _to_async(edit_idea)
async_set_platform_publish_state = _to_async(set_platform_publish_state)
async_get_ready_ideas = _to_async(get_ready_ideas)
async_record_post = _to_async(record_post)
async_record_compose = _to_async(record_compose)
async_has_compose_attempt = _to_async(has_compose_attempt)
async_latest_compose_attempt = _to_async(latest_compose_attempt)
async_mark_posted = _to_async(mark_posted)
async_claim_content_for_publish = _to_async(claim_content_for_publish)
async_clear_halt = _to_async(clear_halt)
async_mark_stale_attempts = _to_async(mark_stale_attempts)
async_pause_idea = _to_async(pause_idea)
async_pause_platform = _to_async(pause_platform)
async_resume_idea = _to_async(resume_idea)
async_resume_platform = _to_async(resume_platform)
async_runtime_flag = _to_async(runtime_flag)
async_schedule_snapshot = _to_async(schedule_snapshot)
async_set_runtime_flag = _to_async(set_runtime_flag)
async_finish_publish_attempt = _to_async(finish_publish_attempt)
async_release_claim = _to_async(release_claim)
async_get_ideas_by_status = _to_async(get_ideas_by_status)
async_idea_summary = _to_async(idea_summary)
async_get_post_history = _to_async(get_post_history)
async_latest_posts_for_ideas = _to_async(latest_posts_for_ideas)
async_init_db = _to_async(init_db)
async_list_connections = _to_async(list_connections)
async_list_contents = _to_async(list_contents)
async_get_contents = _to_async(get_contents)
async_get_content = _to_async(get_content)
async_save_content = _to_async(save_content)
async_approve_content = _to_async(approve_content)
async_approve_latest_contents_for_idea = _to_async(approve_latest_contents_for_idea)
async_pause_content = _to_async(pause_content)
async_resume_content = _to_async(resume_content)
async_latest_contents_for_ideas = _to_async(latest_contents_for_ideas)
async_upsert_imported_idea = _to_async(upsert_imported_idea)
async_list_brands = _to_async(list_brands)
async_get_brand = _to_async(get_brand)
async_create_brand = _to_async(create_brand)
async_update_brand = _to_async(update_brand)
async_set_brand_handle = _to_async(set_brand_handle)
async_touch_brand = _to_async(touch_brand)
async_archive_brand = _to_async(archive_brand)
async_brand_coverage = _to_async(brand_coverage)
async_get_content_variants = _to_async(get_content_variants)


def _rebuild_post_history_without_unique(conn: sqlite3.Connection) -> None:
    """Drop the legacy ``UNIQUE (idea_id, platform)`` so attempts append.

    Older databases only kept the latest row per platform; the current model
    records every attempt. SQLite cannot drop a table-level unique constraint,
    so rebuild and copy the existing history when the index is present.
    """
    for index in conn.execute("PRAGMA index_list(post_history)").fetchall():
        # A partial index (e.g. ``ux_post_history_published``) has the same
        # column list but a WHERE clause; rebuilding on it would drop it and
        # needlessly copy the table.
        if index["partial"]:
            continue
        if not index["unique"]:
            continue
        columns = [
            row["name"]
            for row in conn.execute(f"PRAGMA index_info('{index['name']}')").fetchall()
        ]
        if columns != ["idea_id", "platform"]:
            continue
        conn.execute("ALTER TABLE post_history RENAME TO post_history_legacy")
        conn.execute(_post_history_ddl())
        conn.execute(
            """
            INSERT INTO post_history (
                idea_id, platform, status, error_log, published_url,
                execution_duration, last_posted_at, content_id,
                observed_text, evidence_path, created_at
            )
            SELECT idea_id, platform, status, error_log, published_url,
                   execution_duration, last_posted_at, content_id,
                   observed_text, evidence_path, created_at
            FROM post_history_legacy
            """
        )
        conn.execute("DROP TABLE post_history_legacy")
        return


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Add new columns to existing tables if they don't exist yet."""
    columns = {
        "ideas": [
            "attempt_count INTEGER DEFAULT 0",
            "last_attempt_at TIMESTAMP",
            "cooldown_hours REAL DEFAULT 168",
            "lifetime_days REAL DEFAULT NULL",
            "approved_at TIMESTAMP",
            "paused_at TIMESTAMP",
        ],
        "contents": [
            "approved_at TIMESTAMP",
            "paused_at TIMESTAMP",
        ],
        "connections": [
            "paused_at TIMESTAMP",
        ],
        "post_history": [
            "execution_duration REAL",
            "last_posted_at TIMESTAMP",
            "content_id TEXT",
            "observed_text TEXT",
            "evidence_path TEXT",
        ],
        "brands": [
            "hashtag TEXT",
        ],
    }
    for table, cols in columns.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for col_def in cols:
            col_name = col_def.split()[0]
            if col_name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_def}")
    # Baselines added after a brand existed derive from its display name; an
    # operator-supplied tag is stored once and never follows later renames.
    for row in conn.execute("SELECT key, display_name, hashtag FROM brands").fetchall():
        if not (row["hashtag"] or "").strip():
            conn.execute(
                "UPDATE brands SET hashtag = ? WHERE key = ?",
                (brand_hashtag(row["display_name"], row["key"]), row["key"]),
            )
    # Pacing history lives in post_history; these four ideas columns were
    # written and read by nobody, and the additive list must not resurrect
    # them on a legacy file that still carries them.
    ideas_columns = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    for dead in ("last_posted_at", "execution_duration", "duration_days", "post_count"):
        if dead in ideas_columns:
            conn.execute(f"ALTER TABLE ideas DROP COLUMN {dead}")
    # Columns must exist before the legacy rebuild: it copies them.
    _rebuild_post_history_without_unique(conn)
    # The old unique index made a content repeat physically impossible. The
    # claim now lives on an approved content row, and only one in-flight
    # attempt per content is unique; published rows append for repeats.
    conn.execute("DROP INDEX IF EXISTS ux_post_history_published")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_post_history_attempting "
        "ON post_history(content_id) "
        "WHERE status = 'attempting' AND content_id IS NOT NULL"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_history_pacing "
        "ON post_history(status, last_posted_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_contents_approved_platform "
        "ON contents(approved_at, platform)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_ideas_due ON ideas(status, scheduled_at)"
    )
    _migrate_legacy_platform_tables(conn)
    # The rail's mode override was a runtime flag; it is a setting now.
    row = conn.execute(
        "SELECT value FROM runtime_flags WHERE name = 'scheduler_mode'"
    ).fetchone()
    if row is not None:
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES ('scheduler_mode', ?)",
            (json.dumps(row["value"]),),
        )
        conn.execute("DELETE FROM runtime_flags WHERE name = 'scheduler_mode'")


def _migrate_legacy_platform_tables(conn: sqlite3.Connection) -> None:
    """Fold ``platform_health`` into ``connections`` and drop the legacy tables.

    ``platforms`` and ``platform_health`` were replaced by ``connections``
    (M18S2); existing health rows become uninitialized connections so the
    roster is not silently empty after upgrading.
    """
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "platform_health" in tables:
        rows = conn.execute(
            "SELECT platform_name, last_check FROM platform_health"
        ).fetchall()
        for platform_name, last_check in rows:
            conn.execute(
                """
                INSERT OR IGNORE INTO connections (
                    platform, profile_path, status, last_check
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    platform_name,
                    str(settings.profile_dir(platform_name)),
                    UNINITIALIZED,
                    last_check,
                ),
            )
        conn.execute("DROP TABLE platform_health")
    if "platforms" in tables:
        conn.execute("DROP TABLE platforms")
    for platform in PLATFORMS:
        profile_dir = settings.profile_dir(platform)
        conn.execute(
            """
            INSERT OR IGNORE INTO connections (platform, profile_path, status)
            VALUES (?, ?, ?)
            """,
            (platform, str(profile_dir), connection_status(profile_dir)),
        )
