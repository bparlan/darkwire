"""Numbered schema migrations, recorded in ``PRAGMA user_version``.

Rules for changing the schema:

1. Never edit a released migration. Append ``Migration(LATEST + 1, ...)``.
2. Write ``tests/fixtures/schema/v<new>.sql`` from a fresh database; the
   snapshot test compares the fresh schema to it.
3. A database that already holds data is backed up, and the backup verified,
   before the first pending migration runs.

Version 1 is the baseline: the schema as every install had it before
versioning, built by the idempotent ``INIT_SCHEMA`` plus the legacy in-place
upgrades. Existing databases (``user_version`` 0) pass through it unchanged
in content and are stamped 1.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("autonomedia.migrations")


class SchemaTooNew(RuntimeError):
    """The database was migrated by newer code; refuse rather than corrupt it."""


@dataclass(frozen=True)
class Migration:
    """One numbered schema step: its version, a summary and the function."""

    version: int
    summary: str
    apply: Callable[[sqlite3.Connection], None]


def _v1_baseline(conn: sqlite3.Connection) -> None:
    from autonomedia.core import database  # local: database imports this module

    conn.executescript(database.INIT_SCHEMA)
    database._migrate_schema(conn)


def _v2_events(conn: sqlite3.Connection) -> None:
    """Add the event log; drop ``posting_logs``, which nothing ever wrote.

    Its rows, if any install has some, are carried over as ``legacy`` data on
    a ``schema.migrated`` event rather than silently lost.
    """
    from autonomedia.core import events  # local: keep this module import-light

    conn.executescript(events.SCHEMA)
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    legacy: list[dict[str, Any]] = []
    if "posting_logs" in tables:
        cursor = conn.execute("SELECT * FROM posting_logs ORDER BY id")
        names = [column[0] for column in cursor.description]
        legacy = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
        conn.execute("DROP TABLE posting_logs")
    data: dict[str, Any] = {"version": 2, "summary": "event log"}
    if legacy:
        data["posting_logs"] = legacy
    events.insert(conn, "schema.migrated", **data)


def _v3_idea_kinds(conn: sqlite3.Connection) -> None:
    """Give every idea a kind (plan D2) and an optional longest gap.

    ``RefLink`` and ``SelfPromotion`` ideas become recurring; everything else
    stays one-shot. The count is kept on a ``schema.migrated`` event.
    """
    from autonomedia.core import events  # local: keep this module import-light
    from autonomedia.core.idea_kind import KINDS, ONE_SHOT, RECURRING, RECURRING_TYPES

    existing = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    if "kind" in existing:
        return  # re-run over an applied v3: keep the operator's kinds
    allowed = ", ".join(repr(kind) for kind in KINDS)
    conn.execute(
        f"ALTER TABLE ideas ADD COLUMN kind TEXT NOT NULL DEFAULT {ONE_SHOT!r} "
        f"CHECK (kind IN ({allowed}))"
    )
    conn.execute(
        "ALTER TABLE ideas ADD COLUMN max_gap_days REAL DEFAULT NULL "
        "CHECK (max_gap_days IS NULL OR max_gap_days > 0)"
    )
    types = sorted(RECURRING_TYPES)
    placeholders = ", ".join("?" for _ in types)
    cursor = conn.execute(
        f"UPDATE ideas SET kind = ? WHERE type IN ({placeholders})",
        (RECURRING, *types),
    )
    events.insert(
        conn,
        "schema.migrated",
        version=3,
        summary="idea kinds",
        recurring=cursor.rowcount,
        types=types,
    )


def _v4_idea_archive(conn: sqlite3.Connection) -> None:
    """Archive replaces delete (plan D9): ``ideas.archived_at``."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    if "archived_at" not in existing:
        conn.execute("ALTER TABLE ideas ADD COLUMN archived_at TIMESTAMP")


def _v5_variant_lines(conn: sqlite3.Connection) -> None:
    """``contents.replaces``: which row an edit replaced (plan D11).

    Until now a pair held one line, newest spec wins; that history is kept by
    pointing each spec at the one before it. Reserve rewrites start new lines.
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(contents)")}
    if "replaces" in existing:
        return
    conn.execute("ALTER TABLE contents ADD COLUMN replaces TEXT")
    conn.execute(
        """
        UPDATE contents SET replaces = (
            SELECT prev.id FROM contents prev
            WHERE prev.idea_id = contents.idea_id
              AND prev.platform = contents.platform
              AND CAST(SUBSTR(prev.spec_id, 2) AS INTEGER)
                  < CAST(SUBSTR(contents.spec_id, 2) AS INTEGER)
            ORDER BY CAST(SUBSTR(prev.spec_id, 2) AS INTEGER) DESC
            LIMIT 1
        )
        """
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_contents_replaces ON contents(replaces) "
        "WHERE replaces IS NOT NULL"
    )


def _v6_jobs(conn: sqlite3.Connection) -> None:
    """The ``jobs`` table one background worker drains (plan §4)."""
    from autonomedia.core import jobs  # local: keep this module import-light

    conn.executescript(jobs.SCHEMA)


def _v7_rejected(conn: sqlite3.Connection) -> None:
    """``contents.rejected_at``: a draft rejected in review (P4.3), kept."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(contents)")}
    if "rejected_at" not in existing:
        conn.execute("ALTER TABLE contents ADD COLUMN rejected_at TIMESTAMP")


def _v8_history_indexes(conn: sqlite3.Connection) -> None:
    """Index ``post_history`` by content and by idea × platform.

    The queue reads both per row every tick (spent variants, repeat pacing);
    the 30-day simulation (P5.3) showed them as full scans.
    """
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_history_content "
        "ON post_history(content_id, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_history_pair "
        "ON post_history(idea_id, platform, status)"
    )


def _v9_research(conn: sqlite3.Connection) -> None:
    """Hot topics (plan Phase 7): runs, fetched items, topics; idea lineage."""
    from autonomedia.research import store  # local: keep this module import-light

    conn.executescript(store.SCHEMA)
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    if "source_topic_id" not in existing:
        conn.execute(
            "ALTER TABLE ideas ADD COLUMN source_topic_id INTEGER "
            "REFERENCES topics(id) ON DELETE SET NULL"
        )


def _v10_engagement(conn: sqlite3.Connection) -> None:
    """Engagement: the platform's post id, latest numbers, replies inbox."""
    from autonomedia.engagement import store  # local: keep this module import-light

    existing = {row[1] for row in conn.execute("PRAGMA table_info(post_history)")}
    if "external_id" not in existing:
        conn.execute("ALTER TABLE post_history ADD COLUMN external_id TEXT")
    conn.executescript(store.SCHEMA)


def _v11_one_approval_format(conn: sqlite3.Connection) -> None:
    """Rewrite ISO-8601 ``approved_at`` values in SQLite's format (B6).

    ``CURRENT_TIMESTAMP`` and ``isoformat()`` both wrote these columns. SQLite's
    ``strftime`` applies a written offset, so every value lands in UTC as
    ``YYYY-MM-DD HH:MM:SS``, the format every writer now uses.
    """
    for table in ("contents", "ideas"):
        conn.execute(
            f"UPDATE {table} SET approved_at = strftime('%Y-%m-%d %H:%M:%S', "
            "approved_at) WHERE approved_at LIKE '%T%' "
            "AND strftime('%Y-%m-%d %H:%M:%S', approved_at) IS NOT NULL"
        )


def _v12_history_platform_index(conn: sqlite3.Connection) -> None:
    """Index ``post_history`` by platform, status and time (audit item C6).

    Engagement reads and first-post checks filter one platform's published
    rows by time; without it they scan the whole table.
    """
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_post_history_platform "
        "ON post_history(platform, status, last_posted_at)"
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "baseline schema (pre-versioning installs)", _v1_baseline),
    Migration(2, "events table replaces posting_logs", _v2_events),
    Migration(
        3, "idea kind and longest gap; RefLink/SelfPromotion recurring", _v3_idea_kinds
    ),
    Migration(4, "archive ideas instead of deleting them", _v4_idea_archive),
    Migration(5, "variant lines: contents.replaces", _v5_variant_lines),
    Migration(6, "jobs table for background work", _v6_jobs),
    Migration(7, "reject drafts in review: contents.rejected_at", _v7_rejected),
    Migration(8, "post_history indexes for the queue", _v8_history_indexes),
    Migration(9, "hot-topic research runs, items, topics", _v9_research),
    Migration(10, "engagement numbers and replies inbox", _v10_engagement),
    Migration(11, "one approved_at format", _v11_one_approval_format),
    Migration(12, "post_history index by platform", _v12_history_platform_index),
)
LATEST = MIGRATIONS[-1].version


def current_version(conn: sqlite3.Connection) -> int:
    """The schema version stored in SQLite's ``user_version`` pragma."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _holds_data(conn: sqlite3.Connection) -> bool:
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    return any(
        conn.execute(f"SELECT EXISTS(SELECT 1 FROM {table})").fetchone()[0]
        for table in ("ideas", "contents", "brands", "post_history")
        if table in tables
    )


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply every pending migration in order; return the versions applied.

    The caller holds the database lock. A no-op when already at ``LATEST``,
    so calling it on every request costs one pragma read.
    """
    current = current_version(conn)
    if current > LATEST:
        raise SchemaTooNew(
            f"database is at schema v{current}, this code knows up to v{LATEST}; "
            "update Autonomedia or restore an older backup"
        )
    pending = [m for m in MIGRATIONS if m.version > current]
    if not pending:
        return []
    if _holds_data(conn):
        from autonomedia.core import backup  # local: backup imports database

        backup.create(f"pre-migrate-v{current}-v{LATEST}")
    for migration in pending:
        migration.apply(conn)
        conn.execute(f"PRAGMA user_version = {migration.version}")
        conn.commit()
        logger.info(
            "schema migrated",
            extra={"version": migration.version, "summary": migration.summary},
        )
    return [m.version for m in pending]
