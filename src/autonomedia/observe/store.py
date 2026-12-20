"""Observe storage: the operator's own posts as read, and suggestion cards.

``observed_posts`` keeps one row per platform and post id; a new read replaces
the numbers and text. ``suggestions`` keeps one row per card key
(``rule:platform:subject``). A decided card (accepted or dismissed) stays
closed until the rules propose a different input for it.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.apis import OwnPost

SCHEMA = """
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

#: How far back a read goes, and how long observed posts are kept.
OBSERVE_DAYS = 90
#: Open cards shown at a time; the rest wait, ranked by score.
MAX_OPEN = 5
#: Chat proposals listed at once (M30).
CHAT_LIST_LIMIT = 20
READ_FLAG = "observe_read:{platform}"
OPEN, ACCEPTED, DISMISSED = "open", "accepted", "dismissed"
STATUSES = (OPEN, ACCEPTED, DISMISSED)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _db() -> tuple[Any, Any]:
    from autonomedia.core.database import _db_lock, get_pool

    return _db_lock, get_pool()


def save_posts(platform: str, posts: list[OwnPost]) -> int:
    """Store or refresh ``posts`` for ``platform``; returns how many were written."""
    if not posts:
        return 0
    lock, conn = _db()
    now = _now()
    rows = [
        (
            platform,
            post.external_id,
            post.url,
            post.text,
            post.posted_at,
            post.likes,
            post.reposts,
            post.replies,
            post.quotes,
            json.dumps(post.mentions),
            json.dumps(post.tags),
            int(post.has_link),
            now,
        )
        for post in posts
    ]
    with lock:
        conn.executemany(
            """
            INSERT INTO observed_posts (platform, external_id, url, text, posted_at,
                likes, reposts, replies, quotes, mentions, tags, has_link, observed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(platform, external_id) DO UPDATE SET
                url = excluded.url, text = excluded.text,
                posted_at = excluded.posted_at, likes = excluded.likes,
                reposts = excluded.reposts, replies = excluded.replies,
                quotes = excluded.quotes, mentions = excluded.mentions,
                tags = excluded.tags, has_link = excluded.has_link,
                observed_at = excluded.observed_at
            """,
            rows,
        )
        conn.commit()
    return len(rows)


def prune(days: int = OBSERVE_DAYS, *, now: datetime | None = None) -> int:
    """Delete observed posts older than ``days``; returns how many."""
    cutoff = ((now or datetime.now(UTC)) - timedelta(days=days)).isoformat()
    lock, conn = _db()
    with lock:
        cursor = conn.execute(
            "DELETE FROM observed_posts WHERE posted_at < ?", (cutoff,)
        )
        conn.commit()
        return int(cursor.rowcount)


def platform_posts(
    *,
    platform: str | None = None,
    days: int = OBSERVE_DAYS,
    now: datetime | None = None,
) -> list[tuple[str, OwnPost]]:
    """Observed posts within ``days`` as ``(platform, post)``, newest first."""
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).isoformat()
    sql = "SELECT * FROM observed_posts WHERE posted_at >= ?"
    params: list[Any] = [since]
    if platform:
        sql += " AND platform = ?"
        params.append(platform)
    lock, conn = _db()
    with lock:
        rows = conn.execute(sql + " ORDER BY posted_at DESC", params).fetchall()
    return [
        (
            row["platform"],
            OwnPost(
                external_id=row["external_id"],
                url=row["url"],
                text=row["text"],
                posted_at=row["posted_at"],
                likes=row["likes"],
                reposts=row["reposts"],
                replies=row["replies"],
                quotes=row["quotes"],
                mentions=list(json.loads(row["mentions"] or "[]")),
                tags=list(json.loads(row["tags"] or "[]")),
                has_link=bool(row["has_link"]),
            ),
        )
        for row in rows
    ]


def record_read(platform: str, result: dict[str, Any]) -> None:
    """Remember the last read of ``platform`` (time, rows stored, errors)."""
    from autonomedia.core.database import set_runtime_flag

    set_runtime_flag(
        READ_FLAG.format(platform=platform),
        json.dumps({k: result.get(k) for k in ("at", "stored", "errors")}),
    )


def last_read(platform: str) -> dict[str, Any] | None:
    """The last read of ``platform``, or ``None`` when it was never read."""
    from autonomedia.core.database import runtime_flag

    raw = runtime_flag(READ_FLAG.format(platform=platform))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def input_hash(action: str, payload: dict[str, Any]) -> str:
    """A stable hash of a card's action and input (decides suppression)."""
    text = json.dumps({"action": action, "input": payload}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _card(row: Any) -> dict[str, Any]:
    card = dict(row)
    card["input"] = json.loads(card["input"] or "{}")
    card["evidence"] = json.loads(card["evidence"] or "{}")
    return card


def sync_cards(cards: list[dict[str, Any]]) -> dict[str, int]:
    """Make the open cards match what the rules produced.

    A new key is inserted open. A known key: an open card is refreshed; a
    decided card stays closed while its input hash is unchanged and reopens
    when it changed. An open card the rules no longer produce is deleted.

    Args:
        cards: dicts with ``key``, ``rule``, ``platform``, ``title``,
            ``detail``, ``action``, ``input``, ``evidence`` and ``score``.

    Returns:
        ``{"opened": n, "refreshed": n, "removed": n}``.
    """
    lock, conn = _db()
    now = _now()
    counts = {"opened": 0, "refreshed": 0, "removed": 0}
    keys = [card["key"] for card in cards]
    with lock:
        for card in cards:
            digest = input_hash(card["action"], card["input"])
            known = conn.execute(
                "SELECT status, input_hash FROM suggestions WHERE key = ?",
                (card["key"],),
            ).fetchone()
            values = (
                card["rule"],
                card.get("platform") or "",
                card["title"],
                card.get("detail") or "",
                card["action"],
                json.dumps(card["input"]),
                json.dumps(card.get("evidence") or {}),
                float(card.get("score") or 0),
                digest,
            )
            if known is None:
                conn.execute(
                    "INSERT INTO suggestions (rule, platform, title, detail, action, "
                    "input, evidence, score, input_hash, key, status, created_at, "
                    "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
                    (*values, card["key"], now, now),
                )
                counts["opened"] += 1
            elif known["status"] == OPEN or known["input_hash"] != digest:
                conn.execute(
                    "UPDATE suggestions SET rule = ?, platform = ?, title = ?, "
                    "detail = ?, action = ?, input = ?, evidence = ?, score = ?, "
                    "input_hash = ?, status = 'open', decided_at = NULL, "
                    "updated_at = ? WHERE key = ?",
                    (*values, now, card["key"]),
                )
                counts["opened" if known["status"] != OPEN else "refreshed"] += 1
        marks = ",".join("?" * len(keys))
        # Chat proposals (M30) are not the rules' to remove.
        where = (
            f"status = 'open' AND rule != 'chat' AND key NOT IN ({marks})"
            if keys
            else "status = 'open' AND rule != 'chat'"
        )
        counts["removed"] = conn.execute(
            f"DELETE FROM suggestions WHERE {where}", keys
        ).rowcount
        conn.commit()
    return counts


def list_cards(
    status: str = OPEN, *, limit: int | None = None, chat: bool = False
) -> list[dict[str, Any]]:
    """Cards with ``status``, best first; open cards stop at :data:`MAX_OPEN`.

    Rule cards by default; ``chat`` lists the chat panel's proposals instead
    (M30), newest first and not capped by :data:`MAX_OPEN`.
    """
    if chat:
        cap = limit if limit is not None else CHAT_LIST_LIMIT
        order = "id DESC"
    else:
        cap = limit if limit is not None else (MAX_OPEN if status == OPEN else 100)
        order = "score DESC, id" if status == OPEN else "decided_at DESC, id DESC"
    which = "rule = 'chat'" if chat else "rule != 'chat'"
    lock, conn = _db()
    with lock:
        rows = conn.execute(
            f"SELECT * FROM suggestions WHERE status = ? AND {which} "
            f"ORDER BY {order} LIMIT ?",
            (status, cap),
        ).fetchall()
    return [_card(row) for row in rows]


def get_card(card_id: int) -> dict[str, Any] | None:
    """One card by id, or ``None``."""
    lock, conn = _db()
    with lock:
        row = conn.execute(
            "SELECT * FROM suggestions WHERE id = ?", (card_id,)
        ).fetchone()
    return _card(row) if row else None


def decide(card_id: int, status: str) -> dict[str, Any] | None:
    """Close an open card as ``accepted`` or ``dismissed``; ``None`` if not open."""
    if status not in (ACCEPTED, DISMISSED):
        raise ValueError(f"not a decision: {status}")
    lock, conn = _db()
    now = _now()
    with lock:
        cursor = conn.execute(
            "UPDATE suggestions SET status = ?, decided_at = ?, updated_at = ? "
            "WHERE id = ? AND status = 'open'",
            (status, now, now, card_id),
        )
        conn.commit()
        if not cursor.rowcount:
            return None
    return get_card(card_id)


def open_count() -> int:
    """Open cards the operator sees (at most :data:`MAX_OPEN`)."""
    lock, conn = _db()
    with lock:
        row = conn.execute(
            "SELECT COUNT(*) FROM suggestions WHERE status = 'open' AND rule != 'chat'"
        ).fetchone()
    return min(int(row[0]), MAX_OPEN)


def add_chat_proposal(
    action: str, payload: dict[str, Any], *, title: str, why: str, question: str
) -> dict[str, Any]:
    """Store one proposal from the chat panel as an open card (M30)."""
    import uuid

    lock, conn = _db()
    now = _now()
    with lock:
        cursor = conn.execute(
            "INSERT INTO suggestions (key, rule, platform, title, detail, action, "
            "input, evidence, score, input_hash, status, created_at, updated_at) "
            "VALUES (?, 'chat', '', ?, ?, ?, ?, ?, 0, ?, 'open', ?, ?)",
            (
                f"chat:{uuid.uuid4()}",
                title,
                why,
                action,
                json.dumps(payload),
                json.dumps({"question": question, "why": why}),
                input_hash(action, payload),
                now,
                now,
            ),
        )
        conn.commit()
        card_id = int(cursor.lastrowid or 0)
    card = get_card(card_id)
    assert card is not None
    return card


__all__ = [
    "ACCEPTED",
    "CHAT_LIST_LIMIT",
    "DISMISSED",
    "MAX_OPEN",
    "OBSERVE_DAYS",
    "OPEN",
    "SCHEMA",
    "STATUSES",
    "add_chat_proposal",
    "decide",
    "get_card",
    "input_hash",
    "last_read",
    "list_cards",
    "open_count",
    "platform_posts",
    "prune",
    "record_read",
    "save_posts",
    "sync_cards",
]
