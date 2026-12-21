"""Observe storage: the operator's own posts as read, and suggestion cards.

The SQL lives in ``core/database/observations.py`` (AGENTS.md storage rule);
this module keeps the observe-facing names: it turns rows into ``OwnPost``,
applies the 90-day window, and keeps each platform's last read in a runtime
flag. A decided card (accepted or dismissed) stays closed until the rules
propose a different input for it.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.apis import OwnPost
from autonomedia.core import database
from autonomedia.core.database.observations import (
    CHAT_LIST_LIMIT,
    SCHEMA,
)
from autonomedia.core.database.observations import (
    MAX_OPEN_SUGGESTIONS as MAX_OPEN,
)
from autonomedia.core.database.observations import (
    SUGGESTION_ACCEPTED as ACCEPTED,
)
from autonomedia.core.database.observations import (
    SUGGESTION_DISMISSED as DISMISSED,
)
from autonomedia.core.database.observations import (
    SUGGESTION_OPEN as OPEN,
)
from autonomedia.core.database.observations import (
    SUGGESTION_STATUSES as STATUSES,
)

#: How far back a read goes, and how long observed posts are kept.
OBSERVE_DAYS = 90
READ_FLAG = "observe_read:{platform}"


def save_posts(platform: str, posts: list[OwnPost]) -> int:
    """Store or refresh ``posts`` for ``platform``; returns how many were written."""
    return database.save_observed_posts(
        [{"platform": platform, **asdict(post)} for post in posts]
    )


def prune(days: int = OBSERVE_DAYS, *, now: datetime | None = None) -> int:
    """Delete observed posts older than ``days``; returns how many."""
    cutoff = ((now or datetime.now(UTC)) - timedelta(days=days)).isoformat()
    return database.prune_observed_posts(cutoff)


def platform_posts(
    *,
    platform: str | None = None,
    days: int = OBSERVE_DAYS,
    now: datetime | None = None,
) -> list[tuple[str, OwnPost]]:
    """Observed posts within ``days`` as ``(platform, post)``, newest first."""
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).isoformat()
    found = []
    for row in database.observed_posts(since, platform):
        name = row.pop("platform")
        found.append((str(name), OwnPost(**row)))
    return found


def record_read(platform: str, result: dict[str, Any]) -> None:
    """Remember the last read of ``platform`` (time, rows stored, errors)."""
    database.set_runtime_flag(
        READ_FLAG.format(platform=platform),
        json.dumps({k: result.get(k) for k in ("at", "stored", "errors")}),
    )


def last_read(platform: str) -> dict[str, Any] | None:
    """The last read of ``platform``, or ``None`` when it was never read."""
    raw = database.runtime_flag(READ_FLAG.format(platform=platform))
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def input_hash(action: str, payload: dict[str, Any]) -> str:
    """A stable hash of a card's action and input (decides suppression)."""
    return database.suggestion_input_hash(action, payload)


def sync_cards(cards: list[dict[str, Any]]) -> dict[str, int]:
    """Make the open rule cards match what the rules produced.

    See :func:`autonomedia.core.database.sync_suggestions`.
    """
    return database.sync_suggestions(cards)


def list_cards(
    status: str = OPEN, *, limit: int | None = None, chat: bool = False
) -> list[dict[str, Any]]:
    """Cards with ``status``, best first; open cards stop at :data:`MAX_OPEN`.

    Rule cards by default; ``chat`` lists the chat panel's proposals instead
    (M30), newest first and not capped by :data:`MAX_OPEN`.
    """
    return database.list_suggestions(status, limit=limit, chat=chat)


def get_card(card_id: int) -> dict[str, Any] | None:
    """One card by id, or ``None``."""
    return database.get_suggestion(card_id)


def decide(card_id: int, status: str) -> dict[str, Any] | None:
    """Close an open card as ``accepted`` or ``dismissed``; ``None`` if not open."""
    return database.decide_suggestion(card_id, status)


def reopen(card_id: int) -> bool:
    """Give back a claimed card whose action failed: accepted becomes open again."""
    return database.reopen_suggestion(card_id)


def open_count() -> int:
    """Open cards the operator sees (at most :data:`MAX_OPEN`)."""
    return database.open_suggestion_count()


def add_chat_proposal(
    action: str, payload: dict[str, Any], *, title: str, why: str, question: str
) -> dict[str, Any]:
    """Store one proposal from the chat panel as an open card (M30)."""
    return database.add_chat_suggestion(
        action, payload, title=title, why=why, question=question
    )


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
    "reopen",
    "save_posts",
    "sync_cards",
]
