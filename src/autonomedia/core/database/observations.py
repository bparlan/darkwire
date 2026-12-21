"""Observe storage (M29): ``observed_posts`` and ``suggestions`` (cards).

``observed_posts`` keeps one row per platform and post id; a new read replaces
the numbers and text. ``suggestions`` keeps one row per card key
(``rule:platform:subject``). A decided card (accepted or dismissed) stays
closed until the rules propose a different input for it. ``observe.store``
builds on these and turns rows into ``OwnPost``.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool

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

#: Open rule cards shown at a time; the rest wait, ranked by score.
MAX_OPEN_SUGGESTIONS = 5
#: Chat proposals listed at once (M30), and decided rule cards listed at once.
CHAT_LIST_LIMIT = 20
DECIDED_LIST_LIMIT = 100
SUGGESTION_OPEN, SUGGESTION_ACCEPTED, SUGGESTION_DISMISSED = (
    "open",
    "accepted",
    "dismissed",
)
SUGGESTION_STATUSES = (SUGGESTION_OPEN, SUGGESTION_ACCEPTED, SUGGESTION_DISMISSED)
CHAT_RULE = "chat"

#: One observed post as stored, in column order (without ``observed_at``).
OBSERVED_COLUMNS = (
    "platform",
    "external_id",
    "url",
    "text",
    "posted_at",
    "likes",
    "reposts",
    "replies",
    "quotes",
    "mentions",
    "tags",
    "has_link",
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def suggestion_input_hash(action: str, payload: dict[str, Any]) -> str:
    """A stable hash of a card's action and input (decides suppression)."""
    text = json.dumps({"action": action, "input": payload}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# --- observed_posts ---------------------------------------------------------------
def save_observed_posts(rows: list[dict[str, Any]]) -> int:
    """Insert or refresh observed posts; returns how many were written.

    Each row has every name in :data:`OBSERVED_COLUMNS`; ``mentions`` and
    ``tags`` are lists, ``has_link`` a bool.
    """
    if not rows:
        return 0
    now = _now()
    values = [
        (
            row["platform"],
            row["external_id"],
            row["url"],
            row["text"],
            row["posted_at"],
            row["likes"],
            row["reposts"],
            row["replies"],
            row["quotes"],
            json.dumps(row["mentions"]),
            json.dumps(row["tags"]),
            int(row["has_link"]),
            now,
        )
        for row in rows
    ]
    with _db_lock:
        conn = get_pool()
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
            values,
        )
        conn.commit()
    return len(values)


def prune_observed_posts(before: str) -> int:
    """Delete observed posts posted before ``before`` (ISO); returns how many."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "DELETE FROM observed_posts WHERE posted_at < ?", (before,)
        )
        conn.commit()
        return int(cursor.rowcount)


def observed_posts(since: str, platform: str | None = None) -> list[dict[str, Any]]:
    """Observed posts from ``since`` (ISO) on, newest first, as plain dicts.

    ``mentions`` and ``tags`` come back as lists and ``has_link`` as a bool.
    """
    sql = "SELECT * FROM observed_posts WHERE posted_at >= ?"
    params: list[Any] = [since]
    if platform:
        sql += " AND platform = ?"
        params.append(platform)
    with _db_lock:
        rows = get_pool().execute(sql + " ORDER BY posted_at DESC", params).fetchall()
    found = []
    for row in rows:
        item = {name: row[name] for name in OBSERVED_COLUMNS}
        item["mentions"] = list(json.loads(row["mentions"] or "[]"))
        item["tags"] = list(json.loads(row["tags"] or "[]"))
        item["has_link"] = bool(row["has_link"])
        found.append(item)
    return found


# --- suggestions ------------------------------------------------------------------
def _card(row: Any) -> dict[str, Any]:
    card = dict(row)
    card["input"] = json.loads(card["input"] or "{}")
    card["evidence"] = json.loads(card["evidence"] or "{}")
    return card


def sync_suggestions(cards: list[dict[str, Any]]) -> dict[str, int]:
    """Make the open rule cards match what the rules produced.

    A new key is inserted open. A known key: an open card is refreshed; a
    decided card stays closed while its input hash is unchanged and reopens
    when it changed. An open card the rules no longer produce is deleted.

    Args:
        cards: dicts with ``key``, ``rule``, ``platform``, ``title``,
            ``detail``, ``action``, ``input``, ``evidence`` and ``score``.

    Returns:
        ``{"opened": n, "refreshed": n, "removed": n}``.
    """
    now = _now()
    counts = {"opened": 0, "refreshed": 0, "removed": 0}
    keys = [card["key"] for card in cards]
    with _db_lock:
        conn = get_pool()
        for card in cards:
            digest = suggestion_input_hash(card["action"], card["input"])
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
            elif known["status"] == SUGGESTION_OPEN or known["input_hash"] != digest:
                conn.execute(
                    "UPDATE suggestions SET rule = ?, platform = ?, title = ?, "
                    "detail = ?, action = ?, input = ?, evidence = ?, score = ?, "
                    "input_hash = ?, status = 'open', decided_at = NULL, "
                    "updated_at = ? WHERE key = ?",
                    (*values, now, card["key"]),
                )
                counts[
                    "opened" if known["status"] != SUGGESTION_OPEN else "refreshed"
                ] += 1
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


def list_suggestions(
    status: str = SUGGESTION_OPEN, *, limit: int | None = None, chat: bool = False
) -> list[dict[str, Any]]:
    """Cards with ``status``, best first; open cards stop at the open cap.

    Rule cards by default; ``chat`` lists the chat panel's proposals instead
    (M30), newest first and not capped by :data:`MAX_OPEN_SUGGESTIONS`.
    """
    if chat:
        cap = limit if limit is not None else CHAT_LIST_LIMIT
        order = "id DESC"
    else:
        default = (
            MAX_OPEN_SUGGESTIONS if status == SUGGESTION_OPEN else DECIDED_LIST_LIMIT
        )
        cap = limit if limit is not None else default
        order = (
            "score DESC, id"
            if status == SUGGESTION_OPEN
            else "decided_at DESC, id DESC"
        )
    which = "rule = 'chat'" if chat else "rule != 'chat'"
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                f"SELECT * FROM suggestions WHERE status = ? AND {which} "
                f"ORDER BY {order} LIMIT ?",
                (status, cap),
            )
            .fetchall()
        )
    return [_card(row) for row in rows]


def get_suggestion(card_id: int) -> dict[str, Any] | None:
    """One card by id, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT * FROM suggestions WHERE id = ?", (card_id,))
            .fetchone()
        )
    return _card(row) if row else None


def decide_suggestion(card_id: int, status: str) -> dict[str, Any] | None:
    """Close an open card as ``accepted`` or ``dismissed``; ``None`` if not open.

    The update is atomic (``WHERE status = 'open'``), so of two callers only
    one gets the card: ``observe.cards.accept`` uses it as its claim.
    """
    if status not in (SUGGESTION_ACCEPTED, SUGGESTION_DISMISSED):
        raise ValueError(f"not a decision: {status}")
    now = _now()
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE suggestions SET status = ?, decided_at = ?, updated_at = ? "
            "WHERE id = ? AND status = 'open'",
            (status, now, now, card_id),
        )
        conn.commit()
        if not cursor.rowcount:
            return None
    return get_suggestion(card_id)


def reopen_suggestion(card_id: int) -> bool:
    """Give back a claimed card whose action failed: accepted becomes open again."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE suggestions SET status = 'open', decided_at = NULL, "
            "updated_at = ? WHERE id = ? AND status = 'accepted'",
            (_now(), card_id),
        )
        conn.commit()
        return bool(cursor.rowcount)


def open_suggestion_count() -> int:
    """Open rule cards the operator sees (at most :data:`MAX_OPEN_SUGGESTIONS`)."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT COUNT(*) FROM suggestions "
                "WHERE status = 'open' AND rule != 'chat'"
            )
            .fetchone()
        )
    return min(int(row[0]), MAX_OPEN_SUGGESTIONS)


def add_chat_suggestion(
    action: str, payload: dict[str, Any], *, title: str, why: str, question: str
) -> dict[str, Any]:
    """Store one proposal from the chat panel as an open card (M30)."""
    now = _now()
    with _db_lock:
        conn = get_pool()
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
                suggestion_input_hash(action, payload),
                now,
                now,
            ),
        )
        conn.commit()
        card_id = int(cursor.lastrowid or 0)
    card = get_suggestion(card_id)
    assert card is not None
    return card


def prune_chat_suggestions(
    *, decided_before: str, open_before: str, dry_run: bool = False
) -> int:
    """Delete old chat proposals; returns how many (``dry_run`` only counts).

    Removes chat cards decided before ``decided_before`` and open ones created
    before ``open_before`` (both ISO). Only chat cards: a decided rule card is
    what keeps a dismissed proposal closed, so deleting it would bring the
    proposal back (audit v3.0 B8).
    """
    where = (
        "rule = 'chat' AND ((status != 'open' AND decided_at < ?) "
        "OR (status = 'open' AND created_at < ?))"
    )
    params = (decided_before, open_before)
    with _db_lock:
        conn = get_pool()
        if dry_run:
            row = conn.execute(
                f"SELECT COUNT(*) FROM suggestions WHERE {where}", params
            ).fetchone()
            return int(row[0])
        cursor = conn.execute(f"DELETE FROM suggestions WHERE {where}", params)
        conn.commit()
        return int(cursor.rowcount)


__all__ = [
    "CHAT_LIST_LIMIT",
    "CHAT_RULE",
    "DECIDED_LIST_LIMIT",
    "MAX_OPEN_SUGGESTIONS",
    "OBSERVED_COLUMNS",
    "SCHEMA",
    "SUGGESTION_ACCEPTED",
    "SUGGESTION_DISMISSED",
    "SUGGESTION_OPEN",
    "SUGGESTION_STATUSES",
    "add_chat_suggestion",
    "decide_suggestion",
    "get_suggestion",
    "list_suggestions",
    "observed_posts",
    "open_suggestion_count",
    "prune_chat_suggestions",
    "prune_observed_posts",
    "reopen_suggestion",
    "save_observed_posts",
    "suggestion_input_hash",
    "sync_suggestions",
]
