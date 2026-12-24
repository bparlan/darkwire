"""Engagement storage: the latest numbers per published post, and the inbox.

``post_metrics`` keeps one row per published attempt (the newest reading
replaces the last); ``inbox_items`` keeps every reply, mention and quote once
per platform and id. ``muted_senders`` (schema v24) names senders the operator
does not want to see. Nothing is ever posted from here.

An item is *new* when it is unread, at most ``NEW_DAYS`` old and its sender is
not hidden. Every count and every "unread" list means new in this sense (M40S2).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from autonomedia.apis import METRIC_NAMES, InboxItem, Metrics
from autonomedia.core.events import insert as _event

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

#: Unread items older than this no longer count as new.
NEW_DAYS = 14
#: What the Inbox can be narrowed to; a quote answers a post like a reply does.
Show = Literal["all", "replies", "mentions"]
_KINDS_SHOWN: dict[Show, tuple[str, ...]] = {
    "all": ("reply", "mention", "quote"),
    "replies": ("reply", "quote"),
    "mentions": ("mention",),
}
#: What the API clients write when a platform does not name the author.
UNNAMED = frozenset({"", "@", "unknown", "@unknown"})
_NOT_HIDDEN = (
    "NOT EXISTS (SELECT 1 FROM muted_senders m "
    "WHERE m.platform = i.platform AND m.author = i.author COLLATE NOCASE)"
)
# julianday: the platforms write their times in different ISO forms.
_IS_NEW = (
    "(i.read_at IS NULL AND "
    "COALESCE(julianday(i.published_at), julianday(i.fetched_at)) "
    f">= julianday('now', '-{NEW_DAYS} days') AND {_NOT_HIDDEN})"
)


class UnnamedSender(ValueError):
    """The platform gave no name, so hiding it would hide every such sender."""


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
        "i.kind AS idea_kind, i.topic AS idea_topic, "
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


def replies_to_posts(days: int) -> list[dict[str, Any]]:
    """Replies to and quotes of Darkwire's own posts within ``days``, oldest first.

    Hidden senders are left out.
    """
    lock, conn = _db()
    with lock:
        rows = conn.execute(
            "SELECT i.id, i.history_id, i.author, i.author_name, i.text, i.url "
            "FROM inbox_items i WHERE i.history_id IS NOT NULL "
            f"AND i.kind IN ('reply', 'quote') AND {_NOT_HIDDEN} "
            "AND COALESCE(julianday(i.published_at), julianday(i.fetched_at)) "
            ">= julianday('now', ?) ORDER BY i.id",
            (f"-{days} days",),
        ).fetchall()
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


def _filter(platform: str | None, show: Show) -> tuple[str, list[Any]]:
    """The SQL condition and arguments for what the Inbox shows."""
    kinds = _KINDS_SHOWN[show]
    where = f"{_NOT_HIDDEN} AND i.kind IN ({','.join('?' * len(kinds))})"
    args: list[Any] = [*kinds]
    if platform:
        where += " AND i.platform = ?"
        args.append(platform)
    return where, args


def inbox(
    *,
    unread_only: bool = False,
    platform: str | None = None,
    show: Show = "all",
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Inbox items newest first, each with the URL of the post it answers.

    Hidden senders are left out.

    Args:
        unread_only: only new items.
        platform: only this platform's items, when given.
        show: replies (and quotes), mentions, or all.
        limit: the most rows to return.

    Returns:
        One dict per row: the ``inbox_items`` columns, ``is_new``, ``can_hide``
        and ``post_url``.
    """
    lock, conn = _db()
    where, args = _filter(platform, show)
    if unread_only:
        where += f" AND {_IS_NEW}"
    with lock:
        rows = conn.execute(
            f"SELECT i.*, {_IS_NEW} AS is_new, h.published_url AS post_url "
            "FROM inbox_items i LEFT JOIN post_history h ON h.id = i.history_id "
            f"WHERE {where} ORDER BY COALESCE(julianday(i.published_at), "
            "julianday(i.fetched_at)) DESC, i.id DESC LIMIT ?",
            (*args, limit),
        ).fetchall()
    return [
        {
            **dict(row),
            "is_new": bool(row["is_new"]),
            "can_hide": row["author"].lower() not in UNNAMED,
        }
        for row in rows
    ]


def unread_count(platform: str | None = None, show: Show = "all") -> int:
    """How many inbox items are new."""
    lock, conn = _db()
    where, args = _filter(platform, show)
    with lock:
        row = conn.execute(
            f"SELECT COUNT(*) FROM inbox_items i WHERE {where} AND {_IS_NEW}", args
        ).fetchone()
    return int(row[0])


def unread_by_platform() -> dict[str, int]:
    """New inbox items per platform (M29S2 quests)."""
    lock, conn = _db()
    with lock:
        rows = conn.execute(
            f"SELECT i.platform, COUNT(*) AS n FROM inbox_items i WHERE {_IS_NEW} "
            "GROUP BY i.platform"
        ).fetchall()
    return {row["platform"]: int(row["n"]) for row in rows}


def hide_sender(platform: str, author: str, *, hidden: bool = True) -> bool | None:
    """Hide a sender on one platform, or show them again.

    Returns:
        Whether that changed anything; ``None`` when nobody of that name wrote.

    Raises:
        UnnamedSender: the platform did not name the author.
    """
    if hidden and author.lower() in UNNAMED:
        raise UnnamedSender("the platform did not name this sender")
    lock, conn = _db()
    with lock:
        if not conn.execute(
            "SELECT 1 FROM inbox_items WHERE platform = ? "
            "AND author = ? COLLATE NOCASE LIMIT 1",
            (platform, author),
        ).fetchone():
            return None
        if hidden:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO muted_senders (platform, author, muted_at) "
                "VALUES (?, ?, ?)",
                (platform, author, _now()),
            )
        else:
            cursor = conn.execute(
                "DELETE FROM muted_senders WHERE platform = ? AND author = ?",
                (platform, author),
            )
        changed = bool(cursor.rowcount > 0)
        if changed:
            kind = "inbox.sender_hidden" if hidden else "inbox.sender_shown"
            _event(conn, kind, platform=platform, author=author)
        conn.commit()
    return changed


def hidden_senders() -> list[dict[str, Any]]:
    """Senders the operator hid, the latest first, with how much they wrote."""
    lock, conn = _db()
    with lock:
        rows = conn.execute(
            "SELECT m.platform, m.author, m.muted_at, COUNT(i.id) AS items "
            "FROM muted_senders m LEFT JOIN inbox_items i "
            "ON i.platform = m.platform AND i.author = m.author COLLATE NOCASE "
            "GROUP BY m.platform, m.author ORDER BY m.muted_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def read_between(start: datetime, end: datetime) -> int:
    """Inbox items marked read in ``[start, end)`` (M29S3 recap)."""
    lock, conn = _db()
    with lock:
        row = conn.execute(
            "SELECT COUNT(*) FROM inbox_items WHERE read_at >= ? AND read_at < ?",
            (start.astimezone(UTC).isoformat(), end.astimezone(UTC).isoformat()),
        ).fetchone()
    return int(row[0])


def mark_read(
    item_ids: list[int] | None = None,
    *,
    unread: bool = False,
    platform: str | None = None,
    show: Show = "all",
) -> list[int]:
    """Mark items read, or unread again; return the ids that changed.

    Without ``item_ids`` every unread item the filters show is marked read, old
    ones included, so the ids returned are enough to undo it.
    """
    lock, conn = _db()
    if item_ids is None:
        where, args = _filter(platform, show)
    else:
        where = f"i.id IN ({','.join('?' * len(item_ids)) or 'NULL'})"
        args = [*item_ids]
    undo = unread and item_ids is not None
    where += f" AND i.read_at IS {'NOT ' if undo else ''}NULL"
    with lock:
        ids = [
            int(row["id"])
            for row in conn.execute(
                f"SELECT i.id FROM inbox_items i WHERE {where}", args
            ).fetchall()
        ]
        conn.executemany(
            "UPDATE inbox_items SET read_at = ? WHERE id = ?",
            [(None if undo else _now(), item_id) for item_id in ids],
        )
        conn.commit()
    return ids


__all__ = [
    "NEW_DAYS",
    "SCHEMA",
    "Show",
    "UnnamedSender",
    "hidden_senders",
    "hide_sender",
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
