"""Engagement storage: the latest numbers per published post, and the inbox.

``post_metrics`` keeps one row per published attempt (the newest reading
replaces the last); ``inbox_items`` keeps every reply, mention and quote once
per platform and id. Reading an item marks it read; nothing is ever posted
from here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.apis import METRIC_NAMES, InboxItem, Metrics

SCHEMA = """
CREATE TABLE IF NOT EXISTS post_metrics (
    history_id INTEGER PRIMARY KEY REFERENCES post_history(id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    likes INTEGER,
    reposts INTEGER,
    replies INTEGER,
    quotes INTEGER,
    views INTEGER,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inbox_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    external_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('reply', 'mention', 'quote')),
    author TEXT NOT NULL,
    author_name TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    parent_id TEXT,
    history_id INTEGER REFERENCES post_history(id) ON DELETE SET NULL,
    published_at TEXT,
    fetched_at TEXT NOT NULL,
    read_at TEXT,
    UNIQUE (platform, external_id)
);
CREATE INDEX IF NOT EXISTS ix_inbox_unread ON inbox_items(read_at, published_at);
"""

SYNC_FLAG = "engagement_sync:{platform}"
# Set once a platform's inbox has been read and stored successfully.
INBOX_OK_FLAG = "engagement_inbox_ok:{platform}"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _db() -> tuple[Any, Any]:
    from autonomedia.core.database import _db_lock, get_pool

    return _db_lock, get_pool()


def recent_posts(platform: str, days: int) -> list[dict[str, Any]]:
    """Published attempts on ``platform`` within ``days``, newest first."""
    lock, conn = _db()
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    with lock:
        rows = conn.execute(
            "SELECT id, platform, published_url, external_id, last_posted_at "
            "FROM post_history WHERE platform = ? AND status = 'published' "
            "AND last_posted_at >= ? ORDER BY last_posted_at DESC",
            (platform, since),
        ).fetchall()
    return [dict(row) for row in rows]


def save_metrics(history_id: int, platform: str, metrics: Metrics) -> None:
    """Store the newest numbers for one published attempt, replacing older ones."""
    lock, conn = _db()
    with lock:
        conn.execute(
            "INSERT INTO post_metrics (history_id, platform, likes, reposts, replies, "
            "quotes, views, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(history_id) DO UPDATE SET likes = excluded.likes, "
            "reposts = excluded.reposts, replies = excluded.replies, "
            "quotes = excluded.quotes, views = excluded.views, "
            "fetched_at = excluded.fetched_at",
            (history_id, platform, *(metrics.get(n) for n in METRIC_NAMES), _now()),
        )
        conn.commit()


def save_inbox(
    platform: str,
    items: list[InboxItem],
    history_by_id: dict[str, int],
    *,
    as_read: bool = False,
) -> int:
    """Store new items (known ones are left alone); return how many were new.

    ``as_read`` stores them already read: a platform's first read brings its
    backlog, which the operator has seen on the platform itself.
    """
    lock, conn = _db()
    added = 0
    read_at = _now() if as_read else None
    with lock:
        for item in items:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO inbox_items (platform, external_id, kind, "
                "author, author_name, text, url, parent_id, history_id, "
                "published_at, fetched_at, read_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    platform,
                    item.external_id,
                    item.kind,
                    item.author,
                    item.author_name,
                    item.text,
                    item.url,
                    item.parent_id,
                    history_by_id.get(item.parent_id or ""),
                    item.published_at,
                    _now(),
                    read_at,
                ),
            )
            added += cursor.rowcount
        conn.commit()
    return added


def record_sync(platform: str, result: dict[str, Any]) -> None:
    """Store the result of a platform's last engagement read as a runtime flag."""
    from autonomedia.core.database import set_runtime_flag

    set_runtime_flag(SYNC_FLAG.format(platform=platform), json.dumps(result))


def last_sync(platform: str) -> dict[str, Any] | None:
    """The stored result of the platform's last read; ``None`` if none or unreadable."""
    from autonomedia.core.database import runtime_flag

    raw = runtime_flag(SYNC_FLAG.format(platform=platform))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def inbox_read_before(platform: str) -> bool:
    """Whether a read of the platform's inbox has ever succeeded.

    Until then the next read is the first one, whose backlog is stored as
    read; a failed read never counts (audit v2.0 B16). A database from before
    the marker counts a stored sync whose inbox step succeeded.
    """
    from autonomedia.core.database import runtime_flag

    if runtime_flag(INBOX_OK_FLAG.format(platform=platform)):
        return True
    last = last_sync(platform)
    return last is not None and last.get("inbox_new") is not None


def mark_inbox_read(platform: str) -> None:
    """Record that the platform's inbox was read and stored successfully."""
    from autonomedia.core.database import set_runtime_flag

    set_runtime_flag(INBOX_OK_FLAG.format(platform=platform), _now())


# --- reads for the dashboard -----------------------------------------------------
def posts_with_metrics(days: int, platform: str | None = None) -> list[dict[str, Any]]:
    """Published posts within ``days`` with their latest numbers, newest first."""
    lock, conn = _db()
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    query = (
        "SELECT h.id AS history_id, h.platform, h.published_url AS url, "
        "h.last_posted_at AS posted_at, h.idea_id, "
        "COALESCE(c.body, h.observed_text, '') AS text, c.origin, "
        "i.kind AS idea_kind, "
        "m.likes, m.reposts, m.replies, m.quotes, m.views, m.fetched_at "
        "FROM post_history h LEFT JOIN post_metrics m ON m.history_id = h.id "
        "LEFT JOIN contents c ON c.id = h.content_id "
        "LEFT JOIN ideas i ON i.id = h.idea_id "
        "WHERE h.status = 'published' AND h.last_posted_at >= ?"
    )
    args: list[Any] = [since]
    if platform:
        query += " AND h.platform = ?"
        args.append(platform)
    query += " ORDER BY h.last_posted_at DESC"
    with lock:
        rows = conn.execute(query, args).fetchall()
    return [dict(row) for row in rows]


def totals(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Per-platform sums of every metric, plus the post count."""
    found: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = found.setdefault(
            row["platform"], {"posts": 0, **{n: 0 for n in METRIC_NAMES}}
        )
        bucket["posts"] += 1
        for name in METRIC_NAMES:
            bucket[name] += int(row.get(name) or 0)
    return found


def inbox(
    *, unread_only: bool = False, platform: str | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    """Inbox items newest first, each with the URL of the post it answers.

    Args:
        unread_only: only items not yet marked read.
        platform: only this platform's items, when given.
        limit: the most rows to return.

    Returns:
        One dict per row: the ``inbox_items`` columns plus ``post_url``.
    """
    lock, conn = _db()
    query = (
        "SELECT i.*, h.published_url AS post_url FROM inbox_items i "
        "LEFT JOIN post_history h ON h.id = i.history_id WHERE 1 = 1"
    )
    args: list[Any] = []
    if unread_only:
        query += " AND i.read_at IS NULL"
    if platform:
        query += " AND i.platform = ?"
        args.append(platform)
    query += " ORDER BY COALESCE(i.published_at, i.fetched_at) DESC LIMIT ?"
    args.append(limit)
    with lock:
        rows = conn.execute(query, args).fetchall()
    return [dict(row) for row in rows]


def unread_count() -> int:
    """How many inbox items are not yet marked read."""
    lock, conn = _db()
    with lock:
        row = conn.execute(
            "SELECT COUNT(*) FROM inbox_items WHERE read_at IS NULL"
        ).fetchone()
    return int(row[0])


def unread_by_platform() -> dict[str, int]:
    """Unread inbox items per platform (M29S2 quests)."""
    lock, conn = _db()
    with lock:
        rows = conn.execute(
            "SELECT platform, COUNT(*) AS n FROM inbox_items WHERE read_at IS NULL "
            "GROUP BY platform"
        ).fetchall()
    return {row["platform"]: int(row["n"]) for row in rows}


def read_between(start: datetime, end: datetime) -> int:
    """Inbox items marked read in ``[start, end)`` (M29S3 recap)."""
    lock, conn = _db()
    with lock:
        row = conn.execute(
            "SELECT COUNT(*) FROM inbox_items WHERE read_at >= ? AND read_at < ?",
            (start.astimezone(UTC).isoformat(), end.astimezone(UTC).isoformat()),
        ).fetchone()
    return int(row[0])


def mark_read(item_ids: list[int] | None = None, *, unread: bool = False) -> int:
    """Mark items read (all unread ones when ``item_ids`` is ``None``)."""
    lock, conn = _db()
    value = None if unread else _now()
    with lock:
        if item_ids is None:
            cursor = conn.execute(
                "UPDATE inbox_items SET read_at = ? WHERE read_at IS NULL", (value,)
            )
        else:
            marks = ",".join("?" * len(item_ids)) or "NULL"
            cursor = conn.execute(
                f"UPDATE inbox_items SET read_at = ? WHERE id IN ({marks})",
                (value, *item_ids),
            )
        conn.commit()
    return int(cursor.rowcount)


__all__ = [
    "SCHEMA",
    "inbox",
    "last_sync",
    "mark_read",
    "posts_with_metrics",
    "recent_posts",
    "record_sync",
    "save_inbox",
    "save_metrics",
    "totals",
    "read_between",
    "unread_by_platform",
    "unread_count",
]
