"""Baseline DDL, shared column lists, and legacy in-place upgrades."""

import json
import sqlite3
from datetime import UTC, datetime

from autonomedia.browser.session import connection_status
from autonomedia.core.config import PLATFORMS, settings
from autonomedia.core.database.brands import brand_hashtag
from autonomedia.core.status import (
    UNINITIALIZED,
)

COLUMNS_STR = (
    "id, topic, base_content, status, platforms, verification_status, "
    "created_at, cooldown_hours, type, source_idea, link_url, batch_id, "
    "hashtags, mentions, ai_rewrites, prepared_content, scheduled_at, "
    "error_log, metadata, attempt_count, last_attempt_at, approved_at, paused_at, "
    "lifetime_days, kind, max_gap_days, archived_at, source_topic_id, media_id, "
    "own_frequency, campaign_id, source_note_id, post_language, right_away"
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


# --- Timestamps --------------------------------------------------------------
# SQLite's ``CURRENT_TIMESTAMP`` format (UTC, no offset). Every timestamp column
# that ``CURRENT_TIMESTAMP`` also writes uses it, so one column never mixes two
# formats (audit item B6).
SQLITE_TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"


def _sqlite_now() -> str:
    """Now in UTC, formatted as SQLite's ``CURRENT_TIMESTAMP`` writes it."""
    return datetime.now(UTC).strftime(SQLITE_TIMESTAMP_FORMAT)


# --- Paging and search (audit item A16) --------------------------------------
MAX_PAGE_SIZE = 500
LIKE_ESCAPE = "\\"


def _like_needle(text: str) -> str:
    """``%text%`` with ``%``, ``_`` and the escape character taken literally.

    Use with ``LIKE ? ESCAPE '\\'``.
    """
    escaped = (
        text.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", LIKE_ESCAPE + "%")
        .replace("_", LIKE_ESCAPE + "_")
    )
    return f"%{escaped}%"


def _page_clause(limit: int | None, offset: int, params: list[object]) -> str:
    """A bound ``LIMIT ? OFFSET ?`` clause (appending its values to ``params``).

    ``limit`` is clamped to ``0..MAX_PAGE_SIZE`` and ``offset`` to ``>= 0``;
    ``None`` means no limit and returns an empty clause.
    """
    if limit is None:
        return ""
    params.extend([max(0, min(int(limit), MAX_PAGE_SIZE)), max(0, int(offset))])
    return " LIMIT ? OFFSET ?"


# --- Contents: one draft per idea, platform and spec ------------------------
def _spec_number(spec_id: str) -> int:
    """Return the integer part of a ``v<N>`` spec id (0 when unparsable)."""
    digits = spec_id[1:] if spec_id.startswith("v") else spec_id
    return int(digits) if digits.isdigit() else 0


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
