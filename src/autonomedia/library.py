"""Changing several ideas at once, for the Library page and agents (M38S2)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from autonomedia.content.render import (
    discloses,
    draft_length,
    draft_limit,
    idea_envelope,
    say_referral,
    without_disclosure,
)
from autonomedia.core.database import (
    ImageNeedsAltText,
    approve_content,
    change_ideas,
    get_idea,
    latest_contents_for_ideas,
    live_drafts_of_category,
    pause_content,
    save_content,
    update_category,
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


def _relabelled(row: dict[str, Any]) -> tuple[str, bool]:
    """The draft without ``#ad``, and whether referral words were added to it."""
    body = without_disclosure(row["body"])
    envelope = idea_envelope(get_idea(row["idea_id"]) or {})
    if envelope["referral"]:
        said = say_referral(body, envelope["link"])
        if draft_length(row["platform"], said) <= draft_limit(row["platform"]):
            return said, said != body
    return body, False


def drop_disclosure(category: str) -> int:
    """Take ``#ad`` out of the category's live drafts; how many changed.

    A referral link is then named in plain words instead. When only the label
    goes, a draft keeps its approval and its pause. New words need a new review,
    and so does an image that has no alt text any more.
    """
    changed = 0
    for old in live_drafts_of_category(category):
        body, reworded = _relabelled(old)
        if body == old["body"] or not body:
            continue
        new = save_content(
            old["idea_id"],
            old["platform"],
            body,
            provider=old["provider"],
            model=old["model"],
            replaces=old["id"],
            text_id=old["text_id"],
        )
        changed += 1
        if not old["approved_at"] or reworded:
            continue
        try:
            approve_content(new["id"])
        except ImageNeedsAltText:
            continue
        if old["paused_at"]:
            pause_content(new["id"])
    return changed


def save_category(key: str, **fields: Any) -> dict[str, Any] | None:
    """``update_category``; with ``disclose`` off, its drafts lose ``#ad`` too.

    ``cleaned`` is how many drafts changed. ``None`` for an unknown key.
    """
    saved = update_category(key, **fields)
    if saved is None:
        return None
    off = fields.get("disclose") is False
    return {**saved, "cleaned": drop_disclosure(key) if off else 0}


__all__ = ["change", "disclosure", "drop_disclosure", "save_category"]
