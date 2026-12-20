"""Quests: gaps any front end can pick up (M29S2, plan §9).

The operator and agents see the same list. A quest names the action that
works it when one exists (an agent works ``missing_draft`` with
``drafts.generate``); the others say who works them.
"""

from __future__ import annotations

from typing import Any

#: The most quests listed at once, most useful first.
MAX_QUESTS = 20
KINDS = ("missing_draft", "reserve_short", "replies_waiting")


def _missing_drafts() -> list[dict[str, Any]]:
    from autonomedia.core.database import get_ideas_by_status, latest_contents_for_ideas
    from autonomedia.core.targets import idea_targets

    ideas = [
        idea
        for idea in get_ideas_by_status(None, limit=None)
        if not idea.get("paused_at")
    ]
    drafted = latest_contents_for_ideas([idea["id"] for idea in ideas])
    found = []
    for idea in ideas:
        have = {row["platform"] for row in drafted.get(idea["id"], [])}
        missing = [p for p in idea_targets(idea.get("platforms")) if p not in have]
        if missing:
            found.append(
                {
                    "id": f"missing_draft:{idea['id']}",
                    "kind": "missing_draft",
                    "platform": missing[0] if len(missing) == 1 else "",
                    "platforms": missing,
                    "title": (
                        f"No draft yet for “{idea['topic']}” on {', '.join(missing)}"
                    ),
                    "action": "drafts.generate",
                    "input": {"idea_ids": [idea["id"]]},
                    "count": len(missing),
                    "worked_by": "drafts.generate (agents may run it)",
                }
            )
    return found


def _reserve_short() -> list[dict[str, Any]]:
    from autonomedia import reserve

    return [
        {
            "id": f"reserve_short:{row['idea_id']}:{row['platform']}",
            "kind": "reserve_short",
            "platform": row["platform"],
            "title": (
                f"The reserve for “{row['topic']}” on {row['platform']} is short "
                f"({row['have']} of {row['have'] + row['need']})"
            ),
            "action": None,
            "input": None,
            "count": int(row["need"]),
            "worked_by": "the reserve job (AI on) or the operator",
        }
        for row in reserve.needs()
    ]


def _replies_waiting() -> list[dict[str, Any]]:
    from autonomedia.engagement import store

    return [
        {
            "id": f"replies_waiting:{platform}",
            "kind": "replies_waiting",
            "platform": platform,
            "title": f"{n} {'reply waits' if n == 1 else 'replies wait'} on {platform}",
            "action": None,
            "input": None,
            "count": n,
            "worked_by": "the operator, on the platform",
        }
        for platform, n in sorted(store.unread_by_platform().items())
        if n
    ]


def quests(
    kind: str | None = None, platform: str | None = None
) -> list[dict[str, Any]]:
    """Open quests, optionally one ``kind`` or ``platform``; at most ``MAX_QUESTS``.

    Order: missing drafts (agents can work them), then short reserves, then
    waiting replies; within a kind, the source's own order.
    """
    sources = {
        "missing_draft": _missing_drafts,
        "reserve_short": _reserve_short,
        "replies_waiting": _replies_waiting,
    }
    found: list[dict[str, Any]] = []
    for name in KINDS:
        if kind is None or kind == name:
            found.extend(sources[name]())
    if platform is not None:
        found = [q for q in found if platform in q.get("platforms", [q["platform"]])]
    return found[:MAX_QUESTS]


__all__ = ["KINDS", "MAX_QUESTS", "quests"]
