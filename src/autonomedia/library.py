"""Changing several ideas at once, for the Library page and agents (M38S2)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from autonomedia.content.render import discloses
from autonomedia.core.database import (
    change_ideas,
    get_idea,
    latest_contents_for_ideas,
)


def disclosure(idea_ids: Sequence[str]) -> dict[str, bool]:
    """Whether each known idea's posts carry ``#ad`` now."""
    found = {idea_id: get_idea(idea_id) for idea_id in idea_ids}
    return {
        idea_id: discloses(str(idea["type"])) for idea_id, idea in found.items() if idea
    }


def _outdated(before: dict[str, bool]) -> list[dict[str, Any]]:
    after = disclosure(list(before))
    turned = [idea_id for idea_id in before if after[idea_id] != before[idea_id]]
    if not turned:
        return []
    drafts = latest_contents_for_ideas(turned)
    rows = []
    for idea_id in turned:
        if platforms := sorted({row["platform"] for row in drafts.get(idea_id, [])}):
            topic = (get_idea(idea_id) or {}).get("topic")
            rows.append({"idea_id": idea_id, "topic": topic, "platforms": platforms})
    return rows


def change(
    idea_ids: Sequence[str], *, category: str | None = None, **fields: Any
) -> dict[str, Any]:
    """``change_ideas``, plus the drafts a new ``#ad`` rule leaves ``outdated``.

    Raises:
        UnknownIdea: one of the ideas does not exist; nothing was changed.
    """
    before = disclosure(idea_ids) if category is not None else {}
    result = change_ideas(idea_ids, category=category, **fields)
    return {**result, "outdated": _outdated(before)}


__all__ = ["change", "disclosure"]
