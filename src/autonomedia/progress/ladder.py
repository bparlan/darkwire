"""The setup quest line per platform, and its trust level (M29S2, plan §5, §9).

Every step reads state that already exists (the first-post checklist, the
reserve, the runway); nothing here adds a switch. Each step says what it
unlocks, so progress means a real capability, not a badge.
"""

from __future__ import annotations

from typing import Any

from autonomedia.core.config import CONNECTABLE_PLATFORMS, settings

#: Runway the last step asks for: two weeks of fresh drafts in the queue.
RUNWAY_GOAL_DAYS = 14.0

STEPS = ("connected", "checked", "confirmed", "reserve", "runway")
LABELS = {
    "connected": "Connected",
    "checked": "Checked",
    "confirmed": "First post confirmed",
    "reserve": "Reserve full",
    "runway": f"Runway {RUNWAY_GOAL_DAYS:.0f} days",
}
UNLOCKS = {
    "connected": "ownwire can read your posts and numbers here.",
    "checked": "Drafts for this platform can be trusted to post.",
    "confirmed": "The scheduler may publish here.",
    "reserve": "Recurring posts never wait for a rewrite.",
    "runway": "You can take two weeks off without the queue running dry.",
}
#: Trust levels (plan §5): they describe the state and add no switch.
LEVELS = ("observe", "draft", "rehearse", "live")


def trust_level(
    platform: str, *, connected: bool, confirmed: bool, has_drafts: bool
) -> str | None:
    """The platform's trust level, or ``None`` while it is not connected or off."""
    if not connected or platform not in settings.publishable_platforms:
        return None
    mode = settings.scheduler_mode
    if mode == "live" and settings.publish_enabled and confirmed:
        return "live"
    if mode in ("dry", "live") and has_drafts:
        return "rehearse"
    return "draft" if has_drafts else "observe"


def ladder(platform: str | None = None) -> list[dict[str, Any]]:
    """The quest line of every connectable platform (or of ``platform``).

    Returns:
        One dict per platform: ``platform``, ``on`` (whether ownwire may post
        there), ``connected``, ``level``, ``steps`` (``key``,
        ``label``, ``done``, ``detail``, ``unlocks``), ``next`` (the first step
        not done, or ``None``) and ``done`` (steps done).
    """
    from autonomedia import reserve, stats
    from autonomedia.core import first_post
    from autonomedia.core.database import live_draft_platforms

    checklists = {c["platform"]: c for c in first_post.all_checklists()}
    short: dict[str, int] = {}
    for row in reserve.needs():
        short[row["platform"]] = short.get(row["platform"], 0) + int(row["need"])
    runways = {
        row["platform"]: row.get("runway_days") for row in stats.collect()["platforms"]
    }
    drafted = live_draft_platforms()
    wanted = [platform] if platform else list(CONNECTABLE_PLATFORMS)
    lines = []
    for name in wanted:
        checklist = checklists.get(name, {"steps": [], "confirmed": False})
        first = {step["key"]: step for step in checklist["steps"]}
        runway = runways.get(name)
        done = {
            "connected": bool(first.get("connected", {}).get("done")),
            "checked": bool(first.get("checked", {}).get("done")),
            "confirmed": bool(checklist.get("confirmed")),
            "reserve": short.get(name, 0) == 0,
            "runway": runway is not None and runway >= RUNWAY_GOAL_DAYS,
        }
        detail = {
            "connected": str(first.get("connected", {}).get("detail") or ""),
            "checked": str(first.get("checked", {}).get("detail") or ""),
            "confirmed": str(first.get("confirmed", {}).get("detail") or ""),
            "reserve": f"{short[name]} drafts short"
            if short.get(name)
            else "nothing short",
            "runway": f"{runway} days" if runway is not None else "no publishing cap",
        }
        steps = [
            {
                "key": key,
                "label": LABELS[key],
                "done": done[key],
                "detail": detail[key],
                "unlocks": UNLOCKS[key],
            }
            for key in STEPS
        ]
        pending = [step["key"] for step in steps if not step["done"]]
        lines.append(
            {
                "platform": name,
                "on": name in settings.publishable_platforms,
                "connected": done["connected"],
                "level": trust_level(
                    name,
                    connected=done["connected"],
                    confirmed=done["confirmed"],
                    has_drafts=name in drafted,
                ),
                "steps": steps,
                "next": pending[0] if pending else None,
                "done": len(STEPS) - len(pending),
            }
        )
    return lines


__all__ = ["LEVELS", "RUNWAY_GOAL_DAYS", "STEPS", "UNLOCKS", "ladder", "trust_level"]
