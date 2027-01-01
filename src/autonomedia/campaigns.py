"""Campaigns as the dashboard reads them, and offers to join ideas (M38).

An offer is made in code: ideas with the same topic that are not in one
campaign. ownwire never joins by itself; the operator accepts, or says *not
now* and the offer stays away. :func:`add_text` is the short way to a further
text on a topic: a second idea like the first, joined to it.
"""

from __future__ import annotations

import json
from typing import Any

from autonomedia.core.database import (
    UnknownIdea,
    campaign_ideas,
    get_idea,
    join_campaign,
    leave_campaign,
    runtime_json,
    store_idea,
    update_runtime_json,
)
from autonomedia.core.targets import idea_targets

HIDDEN_FLAG = "campaign_offers_hidden"
EXCERPT_CHARS = 90


def _topic_key(topic: str) -> str:
    return " ".join(str(topic or "").casefold().split())


def _idea(row: dict[str, Any]) -> dict[str, Any]:
    text = " ".join(str(row["base_content"] or "").split())
    cut = text if len(text) <= EXCERPT_CHARS else f"{text[:EXCERPT_CHARS]}…"
    return {
        "id": row["id"],
        "topic": row["topic"],
        "excerpt": cut,
        "paused": row["paused_at"] is not None,
    }


def offers(rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Topics several ideas share without being one campaign, in idea order."""
    rows = campaign_ideas() if rows is None else rows
    hidden = runtime_json(HIDDEN_FLAG)
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if key := _topic_key(row["topic"]):
            groups.setdefault(key, []).append(row)
    found = []
    for key, group in groups.items():
        joined = {row["campaign_id"] for row in group}
        together = len(joined) == 1 and None not in joined
        if len(group) > 1 and key not in hidden and not together:
            found.append(
                {"topic": group[0]["topic"], "ideas": [_idea(row) for row in group]}
            )
    return found


def hide_offer(topic: str, hidden: bool = True) -> None:
    """Hide the offer for ``topic`` (*not now*), or show it again."""

    def change(stored: dict[str, Any]) -> dict[str, Any]:
        if hidden:
            stored[_topic_key(topic)] = True
        else:
            stored.pop(_topic_key(topic), None)
        return stored

    update_runtime_json(HIDDEN_FLAG, change)


def leave(idea_ids: list[str]) -> dict[str, Any]:
    """Take ideas out of their campaign, and do not offer to join them again."""
    result = leave_campaign(idea_ids)
    left = set(idea_ids)
    for row in campaign_ideas():
        if row["id"] in left:
            hide_offer(row["topic"])
    return result


def add_text(idea_id: str, content: str) -> str:
    """Give an idea one more text, and return the new text's idea id.

    It has the idea's topic, platforms, link, hashtags and rhythm; the texts take
    turns from then on. Its posts are in the language it is written in.

    Raises:
        UnknownIdea: there is no such idea, or it is archived.
        ValueError: the text is empty.
    """
    idea = get_idea(idea_id)
    if idea is None or idea["archived_at"]:
        raise UnknownIdea(f"unknown idea: {idea_id}")
    if not content.strip():
        raise ValueError("write a text first")
    new = store_idea(
        idea["topic"],
        content.strip(),
        idea_targets(idea["platforms"]),
        idea["cooldown_hours"],
        idea["lifetime_days"],
        idea["kind"],
        idea["max_gap_days"],
        category=idea["type"],
        follow=not idea["own_frequency"],
        link_url=idea["link_url"],
        hashtags=json.loads(idea["hashtags"] or "[]"),
        right_away=bool(idea["right_away"]),
    )
    join_campaign([idea_id, new], idea["topic"])
    return new


def overview() -> dict[str, Any]:
    """Campaigns of two or more ideas with their members, and the open offers."""
    rows = campaign_ideas()
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["campaign_id"]:
            entry = found.setdefault(
                row["campaign_id"],
                {"id": row["campaign_id"], "name": row["campaign_name"], "ideas": []},
            )
            entry["ideas"].append(_idea(row))
    return {"campaigns": list(found.values()), "offers": offers(rows)}


__all__ = ["add_text", "hide_offer", "leave", "offers", "overview"]
