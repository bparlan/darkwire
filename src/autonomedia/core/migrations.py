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


def _script(conn: sqlite3.Connection, sql: str) -> None:
    """Run a multi-statement script inside the current transaction.

    ``executescript`` commits before it runs, which would make a migration
    half-applied after a crash (audit v2.0 B11); this runs one statement at a
    time instead.
    """
    statement = ""
    for line in sql.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            if statement.strip():
                conn.execute(statement)
            statement = ""
    if statement.strip():
        conn.execute(statement)


def _v1_baseline(conn: sqlite3.Connection) -> None:
    from autonomedia.core import database  # local: database imports this module

    _script(conn, database.INIT_SCHEMA)
    database._migrate_schema(conn)


def _v2_events(conn: sqlite3.Connection) -> None:
    """Add the event log; drop ``posting_logs``, which nothing ever wrote.

    Its rows, if any install has some, are carried over as ``legacy`` data on
    a ``schema.migrated`` event rather than silently lost.
    """
    from autonomedia.core import events  # local: keep this module import-light

    _script(conn, events.SCHEMA)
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
    if "kind" not in existing:
        allowed = ", ".join(repr(kind) for kind in KINDS)
        conn.execute(
            f"ALTER TABLE ideas ADD COLUMN kind TEXT NOT NULL DEFAULT {ONE_SHOT!r} "
            f"CHECK (kind IN ({allowed}))"
        )
    if "max_gap_days" not in existing:
        conn.execute(
            "ALTER TABLE ideas ADD COLUMN max_gap_days REAL DEFAULT NULL "
            "CHECK (max_gap_days IS NULL OR max_gap_days > 0)"
        )
    if "kind" in existing:
        return  # re-run over an applied v3: keep the operator's kinds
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

    _script(conn, jobs.SCHEMA)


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

    _script(conn, store.SCHEMA)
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
    _script(conn, store.SCHEMA)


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


def _v13_one_posted_format(conn: sqlite3.Connection) -> None:
    """Rewrite SQLite-format ``post_history.last_posted_at`` as ISO (v2.0 D1).

    A link recorded on a ``needs_review`` attempt copied ``created_at``
    (``YYYY-MM-DD HH:MM:SS``, UTC) while every other writer stores ISO-8601;
    the text comparisons in MAX and ORDER BY then picked the wrong row.
    """
    conn.execute(
        "UPDATE post_history SET last_posted_at = "
        "strftime('%Y-%m-%dT%H:%M:%S+00:00', last_posted_at) "
        "WHERE last_posted_at IS NOT NULL AND last_posted_at NOT LIKE '%T%' "
        "AND strftime('%Y-%m-%dT%H:%M:%S+00:00', last_posted_at) IS NOT NULL"
    )


# Frozen copy of ``observe.store.SCHEMA`` as v14 shipped it (audit v3.0 F2):
# a later edit to the live constant must not change what v14 means.
_V14_OBSERVE_SQL = """
CREATE TABLE IF NOT EXISTS observed_posts (
    platform TEXT NOT NULL,
    external_id TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    posted_at TEXT NOT NULL,
    likes INTEGER,
    reposts INTEGER,
    replies INTEGER,
    quotes INTEGER,
    mentions TEXT NOT NULL DEFAULT '[]',
    tags TEXT NOT NULL DEFAULT '[]',
    has_link INTEGER NOT NULL DEFAULT 0,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (platform, external_id)
);
CREATE INDEX IF NOT EXISTS ix_observed_posted ON observed_posts(posted_at);
CREATE TABLE IF NOT EXISTS suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    rule TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    input TEXT NOT NULL DEFAULT '{}',
    evidence TEXT NOT NULL DEFAULT '{}',
    score REAL NOT NULL DEFAULT 0,
    input_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'accepted', 'dismissed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_suggestions_status ON suggestions(status, score);
"""


def _v14_observe(conn: sqlite3.Connection) -> None:
    """Observe (M29): the operator's own posts as read, and suggestion cards."""
    _script(conn, _V14_OBSERVE_SQL)


def _v15_draft_origin(conn: sqlite3.Connection) -> None:
    """Who asked for each draft (M29S2); older rows stay ``NULL`` (unknown)."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(contents)")}
    if "origin" not in existing:
        conn.execute("ALTER TABLE contents ADD COLUMN origin TEXT")


def _v16_auto_approval(conn: sqlite3.Connection) -> None:
    """When a draft was auto-approved, and until when it may be vetoed (M31S2)."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(contents)")}
    for column in ("auto_approved_at", "veto_until"):
        if column not in existing:
            conn.execute(f"ALTER TABLE contents ADD COLUMN {column} TEXT")


# Frozen copy of ``core.database.media.SCHEMA`` as v17 shipped it (audit v3.0 F2).
_V17_MEDIA_SQL = """
CREATE TABLE IF NOT EXISTS media (
    id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    path TEXT NOT NULL,
    mime TEXT NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    bytes INTEGER NOT NULL,
    alt_text TEXT NOT NULL DEFAULT '',
    alt_origin TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def _v17_media(conn: sqlite3.Connection) -> None:
    """Images (M32S1): stored files, the idea's image, the draft's image and alt."""
    _script(conn, _V17_MEDIA_SQL)
    for table, columns in (
        ("ideas", ("media_id",)),
        ("contents", ("media_id", "media_alt")),
    ):
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for column in columns:
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")


def _v18_idea_origin(conn: sqlite3.Connection) -> None:
    """Who wrote each idea (audit v3.0 A1); index auto-approvals (E2).

    Older ideas stay ``NULL``, read as the operator's: before this version only
    the operator's own screens and the CLI wrote ideas on most installs. The
    partial index serves ``auto_approved_since``, which the rail polls.
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    if "origin" not in existing:
        conn.execute("ALTER TABLE ideas ADD COLUMN origin TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_contents_auto_approved "
        "ON contents(auto_approved_at) WHERE auto_approved_at IS NOT NULL"
    )


#: v19 categories: key, label, kind, cooldown hours, longest gap, platforms, #ad.
#: The rhythm is used only when no active idea of the type has one to copy.
_V19_SEEDS: tuple[tuple[str, str, str, float, float | None, str, int], ...] = (
    (
        "SelfPromotion",
        "Own work",
        "recurring",
        672.0,
        42.0,
        '["mastodon", "linkedin", "x", "threads", "bluesky", "facebook_pages"]',
        0,
    ),
    (
        "RefLink",
        "Referral links",
        "recurring",
        672.0,
        42.0,
        '["mastodon", "x", "bluesky", "threads"]',
        1,
    ),
    ("idea", "One-shots", "one_shot", 168.0, None, "[]", 0),
)


def _v19_categories(conn: sqlite3.Connection) -> None:
    """Categories (M35): the rhythm ideas of one ``type`` share.

    No idea's rhythm changes. Each type in use becomes a category with the
    rhythm and platforms most of its active ideas have, and only ideas with
    exactly that rhythm are marked as followers (``own_frequency = 0``).
    """
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    if "own_frequency" not in existing:
        conn.execute(
            "ALTER TABLE ideas ADD COLUMN own_frequency INTEGER NOT NULL DEFAULT 1"
        )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS categories ("
        "key TEXT PRIMARY KEY, label TEXT NOT NULL, "
        "kind TEXT NOT NULL DEFAULT 'recurring' "
        "CHECK (kind IN ('one_shot', 'recurring')), "
        "cooldown_hours REAL NOT NULL DEFAULT 168, lifetime_days REAL, "
        "max_gap_days REAL, platforms TEXT NOT NULL DEFAULT '[]', "
        "hashtags TEXT NOT NULL DEFAULT '[]', "
        "disclose INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    if conn.execute("SELECT 1 FROM categories").fetchone():
        return  # re-run over an applied v19: keep the operator's categories
    known = {seed[0] for seed in _V19_SEEDS}
    others = [
        (row[0], row[0], "one_shot", 168.0, None, "[]", 0)
        for row in conn.execute("SELECT DISTINCT type FROM ideas ORDER BY type")
        if row[0] and row[0] not in known
    ]
    active = "type = ? AND paused_at IS NULL AND archived_at IS NULL"
    for position, seed in enumerate((*_V19_SEEDS, *others), start=1):
        key, label, kind, hours, gap, platforms, disclose = seed
        lifetime = None
        common = conn.execute(
            "SELECT kind, cooldown_hours, lifetime_days, max_gap_days FROM ideas "
            f"WHERE {active} AND cooldown_hours IS NOT NULL "
            "GROUP BY 1, 2, 3, 4 ORDER BY COUNT(*) DESC, 2 DESC LIMIT 1",
            (key,),
        ).fetchone()
        if common:
            kind, hours, lifetime, gap = tuple(common)
        targets = conn.execute(
            f"SELECT platforms FROM ideas WHERE {active} "
            "GROUP BY 1 ORDER BY COUNT(*) DESC, 1 LIMIT 1",
            (key,),
        ).fetchone()
        if targets and key != "idea":
            platforms = targets[0] or "[]"
        conn.execute(
            "INSERT INTO categories (key, label, kind, cooldown_hours, "
            "lifetime_days, max_gap_days, platforms, disclose, position) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (key, label, kind, hours, lifetime, gap, platforms, disclose, position),
        )
    conn.execute(
        "UPDATE ideas SET own_frequency = 0 WHERE EXISTS ("
        "SELECT 1 FROM categories c WHERE c.key = ideas.type "
        "AND c.kind = ideas.kind AND c.cooldown_hours = ideas.cooldown_hours "
        "AND c.lifetime_days IS ideas.lifetime_days "
        "AND c.max_gap_days IS ideas.max_gap_days)"
    )


def _v20_shared_texts(conn: sqlite3.Connection) -> None:
    """Shared texts (M36S2): one wording for several platforms' drafts.

    Existing drafts keep ``text_id`` empty: each is its platform's own.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS texts ("
        "id TEXT PRIMARY KEY, idea_id TEXT NOT NULL, "
        "size TEXT NOT NULL CHECK (size IN ('short', 'long')), "
        "body TEXT NOT NULL, source TEXT NOT NULL, "
        "provider TEXT NOT NULL, model TEXT NOT NULL, origin TEXT, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS texts_idea ON texts (idea_id, size)")
    existing = {row[1] for row in conn.execute("PRAGMA table_info(contents)")}
    if "text_id" not in existing:
        conn.execute("ALTER TABLE contents ADD COLUMN text_id TEXT")


def _v21_refreshes(conn: sqlite3.Connection) -> None:
    """Refreshes (M36S3): the posted draft a refreshed text follows."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(contents)")}
    if "refreshes" not in existing:
        conn.execute("ALTER TABLE contents ADD COLUMN refreshes TEXT")


def _v22_campaigns(conn: sqlite3.Connection) -> None:
    """Campaigns (M38): ideas on one topic whose texts take turns.

    Nothing is joined here: every idea stays a campaign of its own.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS campaigns ("
        "id TEXT PRIMARY KEY, name TEXT NOT NULL, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    if "campaign_id" not in existing:
        conn.execute("ALTER TABLE ideas ADD COLUMN campaign_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS ideas_campaign ON ideas (campaign_id)")


def _v23_pins(conn: sqlite3.Connection) -> None:
    """Set times (M40): when the operator wants an approved draft to post."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(contents)")}
    if "pinned_at" not in existing:
        conn.execute("ALTER TABLE contents ADD COLUMN pinned_at TEXT")


def _v24_muted_senders(conn: sqlite3.Connection) -> None:
    """Senders whose replies the operator does not want to see (M40)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS muted_senders ("
        "platform TEXT NOT NULL, author TEXT NOT NULL COLLATE NOCASE, "
        "muted_at TEXT NOT NULL, PRIMARY KEY (platform, author))"
    )


def _v25_notes(conn: sqlite3.Connection) -> None:
    """Notes (M41): private thoughts, and the note an idea was made from."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS notes ("
        "id TEXT PRIMARY KEY, text TEXT NOT NULL, source TEXT NOT NULL, "
        "created_at TIMESTAMP NOT NULL, edited_at TIMESTAMP, dropped_at TIMESTAMP)"
    )
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    if "source_note_id" not in existing:
        conn.execute(
            "ALTER TABLE ideas ADD COLUMN source_note_id TEXT "
            "REFERENCES notes(id) ON DELETE SET NULL"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ideas_source_note ON ideas (source_note_id) "
        "WHERE source_note_id IS NOT NULL"
    )


def _v26_questions(conn: sqlite3.Connection) -> None:
    """Questions (M41S2): one a day at most; an answer is a note."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS questions ("
        "id TEXT PRIMARY KEY, kind TEXT NOT NULL, "
        "subject_type TEXT NOT NULL, subject_id TEXT NOT NULL, "
        "text TEXT NOT NULL, language TEXT NOT NULL, "
        "parent_id TEXT REFERENCES questions(id) ON DELETE SET NULL, "
        "status TEXT NOT NULL DEFAULT 'open' "
        "CHECK (status IN ('open', 'answered', 'skipped', 'expired')), "
        "asked_at TIMESTAMP NOT NULL, later_until TIMESTAMP, closed_at TIMESTAMP)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_questions_open ON questions(status) "
        "WHERE status = 'open'"
    )
    existing = {row[1] for row in conn.execute("PRAGMA table_info(notes)")}
    if "question_id" not in existing:
        conn.execute(
            "ALTER TABLE notes ADD COLUMN question_id TEXT "
            "REFERENCES questions(id) ON DELETE SET NULL"
        )


def _v27_post_language(conn: sqlite3.Connection) -> None:
    """Follow-ups that extend a note, and the language of an idea's posts (M41S3)."""
    for table, column, kind in (
        ("questions", "note_chars", "INTEGER"),
        ("ideas", "post_language", "TEXT"),
    ):
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def _v28_site_posts(conn: sqlite3.Connection) -> None:
    """The posts of the operator's website (M42S1)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS site_posts ("
        "name TEXT PRIMARY KEY, url TEXT NOT NULL, text_url TEXT, "
        "title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', "
        "lang TEXT NOT NULL, date TEXT NOT NULL, section TEXT NOT NULL DEFAULT '', "
        "series TEXT, tags TEXT NOT NULL DEFAULT '[]', image TEXT, translation TEXT, "
        "shareable INTEGER NOT NULL DEFAULT 0, "
        "seen_at TIMESTAMP NOT NULL, gone_at TIMESTAMP)"
    )


def _v29_articles(conn: sqlite3.Connection) -> None:
    """Articles for the operator's website; every saved text is kept (M43S1)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS articles ("
        "id TEXT PRIMARY KEY, "
        "source_note_id TEXT REFERENCES notes(id) ON DELETE SET NULL, "
        "agents_may_read INTEGER NOT NULL DEFAULT 0, "
        "created_at TIMESTAMP NOT NULL, archived_at TIMESTAMP)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS articles_source_note ON articles (source_note_id) "
        "WHERE source_note_id IS NOT NULL"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS article_versions ("
        "article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE CASCADE, "
        "number INTEGER NOT NULL, name TEXT NOT NULL, title TEXT NOT NULL, "
        "description TEXT NOT NULL, lang TEXT NOT NULL, section TEXT NOT NULL, "
        "series TEXT NOT NULL, translation_of TEXT NOT NULL, image TEXT NOT NULL, "
        "categories TEXT NOT NULL, tags TEXT NOT NULL, body TEXT NOT NULL, "
        "origin TEXT NOT NULL, saved_at TIMESTAMP NOT NULL, "
        "PRIMARY KEY (article_id, number))"
    )


def _v30_article_approval(conn: sqlite3.Connection) -> None:
    """The approved version of an article, and the categories of a site post (M43S2)."""
    wanted = {
        "articles": {
            "approved_version": "INTEGER",
            "approved_at": "TIMESTAMP",
            "approved_hash": "TEXT",
        },
        "site_posts": {"categories": "TEXT NOT NULL DEFAULT '[]'"},
    }
    for table, columns in wanted.items():
        there = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for column, kind in columns.items():
            if column not in there:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def _v31_article_posts(conn: sqlite3.Connection) -> None:
    """How far an article is on its way to the website (M43S3)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS article_posts ("
        "article_id TEXT PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE, "
        "version INTEGER NOT NULL, repository TEXT NOT NULL, branch TEXT NOT NULL, "
        "path TEXT NOT NULL, file_sha TEXT NOT NULL, url TEXT NOT NULL, "
        "started_at TIMESTAMP NOT NULL, step_at TIMESTAMP NOT NULL, "
        "commit_sha TEXT, pull_number INTEGER, pull_url TEXT, merged_at TIMESTAMP, "
        "published_at TIMESTAMP, stuck_at TIMESTAMP, ended_at TIMESTAMP, "
        "reason TEXT, note TEXT, removal_url TEXT)"
    )


def _v33_right_away(conn: sqlite3.Connection) -> None:
    """``ideas.right_away``: a one-time idea not spread over a week (M47S2)."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ideas)")}
    if "right_away" not in existing:
        conn.execute(
            "ALTER TABLE ideas ADD COLUMN right_away INTEGER NOT NULL DEFAULT 0"
        )


def _v32_note_words(conn: sqlite3.Connection) -> None:
    """Whose words a note holds, and the messages it came from (M45S1)."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(notes)")}
    for name, kind in (
        ("theirs", "TEXT"),
        ("theirs_by", "TEXT"),
        ("theirs_link", "TEXT"),
        ("whose_open", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in existing:
            conn.execute(f"ALTER TABLE notes ADD COLUMN {name} {kind}")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS note_messages ("
        "ref TEXT PRIMARY KEY, "
        "note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE, "
        "words TEXT)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS note_messages_note ON note_messages (note_id)"
    )


def _v34_note_tags(conn: sqlite3.Connection) -> None:
    """The operator's own tags on a note (M45S2)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS note_tags ("
        "note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE, "
        "tag TEXT NOT NULL, "
        "PRIMARY KEY (note_id, tag))"
    )


def _v35_audiences(conn: sqlite3.Connection) -> None:
    """Audience prompts per platform; the newest row of a platform counts (M49)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS audiences ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "platform TEXT NOT NULL, "
        "text TEXT NOT NULL, "
        "saved_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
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
    Migration(13, "one last_posted_at format", _v13_one_posted_format),
    Migration(14, "observed posts and suggestion cards", _v14_observe),
    Migration(15, "who asked for each draft: contents.origin", _v15_draft_origin),
    Migration(16, "auto-approval and veto window on contents", _v16_auto_approval),
    Migration(17, "images: media table, ideas and contents media_id", _v17_media),
    Migration(18, "who wrote each idea; auto-approval index", _v18_idea_origin),
    Migration(19, "categories with a shared rhythm", _v19_categories),
    Migration(20, "one text for several platforms: texts", _v20_shared_texts),
    Migration(21, "refreshed texts: contents.refreshes", _v21_refreshes),
    Migration(22, "campaigns: ideas whose texts take turns", _v22_campaigns),
    Migration(23, "posts at a set time: contents.pinned_at", _v23_pins),
    Migration(24, "inbox senders the operator hid", _v24_muted_senders),
    Migration(25, "private notes; ideas.source_note_id", _v25_notes),
    Migration(26, "questions; notes.question_id", _v26_questions),
    Migration(27, "questions.note_chars; ideas.post_language", _v27_post_language),
    Migration(28, "the website's posts: site_posts", _v28_site_posts),
    Migration(29, "articles and their versions", _v29_articles),
    Migration(30, "approved articles; site categories", _v30_article_approval),
    Migration(31, "articles on their way to the website", _v31_article_posts),
    Migration(32, "whose words a note holds; note_messages", _v32_note_words),
    Migration(33, "one-time ideas that go out at once", _v33_right_away),
    Migration(34, "tags on notes: note_tags", _v34_note_tags),
    Migration(35, "an audience for each platform", _v35_audiences),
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
        # One explicit transaction per migration: SQLite DDL is transactional,
        # so a crash leaves the previous version whole (audit v2.0 B11).
        if conn.in_transaction:
            conn.commit()
        conn.execute("BEGIN")
        try:
            migration.apply(conn)
            conn.execute(f"PRAGMA user_version = {migration.version}")
        except BaseException:
            conn.rollback()
            raise
        conn.commit()
        logger.info(
            "schema migrated",
            extra={"version": migration.version, "summary": migration.summary},
        )
    return [m.version for m in pending]
