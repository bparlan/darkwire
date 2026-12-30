"""How often ideas ask to post, and whether the platforms can take it (M35).

Pure arithmetic over the ideas, the daily caps and the categories. It only
answers: nothing here saves, schedules or approves.
"""

from __future__ import annotations

import math
from typing import Any

from autonomedia.core.config import CONNECTABLE_PLATFORMS, settings
from autonomedia.core.database import _db_lock, get_pool, list_categories
from autonomedia.core.idea_kind import MAX_GAP_DAYS_LIMIT, RECURRING
from autonomedia.core.targets import idea_targets

HOURS_PER_DAY = 24
HOURS_PER_WEEK = 168
DAYS_PER_WEEK = 7
#: Rhythms offered as one click, in days.
PRESET_DAYS = (7, 14, 28, 56)
#: How late a recurring post may be before it counts as overdue.
SLACK_DAYS = 14


def longest_gap(days: float) -> float | None:
    """The longest gap for a rhythm of ``days``; ``None`` = the setting.

    The setting alone would call a post that returns every four weeks late
    after two days, and one that returns every eight weeks late always.
    """
    gap = math.ceil(days) + SLACK_DAYS
    if gap <= settings.recurring_max_gap_days:
        return None
    return min(float(gap), MAX_GAP_DAYS_LIMIT)


def own_rhythm(
    kind: str,
    every_days: float | None,
    lifetime_days: float | None = None,
    right_away: bool = False,
) -> dict[str, Any]:
    """A rhythm of an idea's own as the ``ideas`` columns."""
    days = every_days if kind == RECURRING else None
    return {
        "kind": kind,
        "cooldown_hours": every_days * HOURS_PER_DAY if every_days else HOURS_PER_WEEK,
        "lifetime_days": lifetime_days if days else None,
        "max_gap_days": longest_gap(days) if days else None,
        "right_away": right_away and kind != RECURRING,
    }


def _recurring_ideas() -> list[dict[str, Any]]:
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT id, type, own_frequency, cooldown_hours, platforms FROM ideas "
                "WHERE kind = ? AND paused_at IS NULL AND archived_at IS NULL",
                (RECURRING,),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


def _per_week(cooldown_hours: float | None) -> float:
    """Posts a week for a rhythm; no more than hourly, so 0 is not infinite."""
    hours = HOURS_PER_WEEK if cooldown_hours is None else float(cooldown_hours)
    return HOURS_PER_WEEK / max(hours, 1.0)


def _rows(
    ideas: list[dict[str, Any]], every: dict[str, float] | None = None
) -> list[dict[str, Any]]:
    """Asked and allowed per platform; ``every`` overrides category hours."""
    asked = dict.fromkeys(CONNECTABLE_PLATFORMS, 0.0)
    for idea in ideas:
        hours = idea["cooldown_hours"]
        if every and not idea["own_frequency"] and idea["type"] in every:
            hours = every[idea["type"]]
        for platform in idea_targets(idea["platforms"]):
            if platform in asked:
                asked[platform] += _per_week(hours)
    caps = settings.sched_platform_caps
    switched_on = settings.publishable_platforms
    return [
        {
            "platform": platform,
            "asked": round(asked[platform], 1),
            "allowed": allowed,
            "over": platform in switched_on and asked[platform] > allowed + 0.05,
            "on": platform in switched_on,
        }
        for platform in CONNECTABLE_PLATFORMS
        for allowed in (int(caps.get(platform, 0)) * DAYS_PER_WEEK,)
    ]


def fit(
    platforms: list[str] | None = None,
    days: float | None = None,
    exclude: str | None = None,
) -> list[dict[str, Any]]:
    """Regular posts a week per platform against its daily cap.

    With ``platforms`` and ``days`` one more idea of that rhythm is counted;
    ``exclude`` leaves out the stored version of the idea being edited.
    """
    ideas = [idea for idea in _recurring_ideas() if idea["id"] != exclude]
    if platforms and days:
        ideas.append(
            {
                "id": None,
                "type": None,
                "own_frequency": 1,
                "cooldown_hours": days * HOURS_PER_DAY,
                "platforms": platforms,
            }
        )
    return _rows(ideas)


def propose() -> list[dict[str, Any]]:
    """Slower category rhythms that make every platform fit; empty if they do.

    Each step slows the category that posts most often. What the ideas' own
    rhythms ask cannot be changed here, so the result may still not fit.
    """
    ideas = _recurring_ideas()
    before = {
        c["key"]: float(c["cooldown_hours"])
        for c in list_categories()
        if c["kind"] == RECURRING and c["following"]
    }
    every = dict(before)
    while any(row["over"] for row in _rows(ideas, every)):
        steps = {
            key: next((d * HOURS_PER_DAY for d in PRESET_DAYS if d * 24 > hours), None)
            for key, hours in every.items()
        }
        slower = [key for key, hours in steps.items() if hours is not None]
        if not slower:
            break
        key = min(slower, key=lambda k: (every[k], k))
        every[key] = float(steps[key] or every[key])
    return [
        {
            "key": key,
            "from_days": before[key] / HOURS_PER_DAY,
            "to_days": hours / HOURS_PER_DAY,
        }
        for key, hours in every.items()
        if hours != before[key]
    ]


__all__ = ["PRESET_DAYS", "SLACK_DAYS", "fit", "longest_gap", "own_rhythm", "propose"]
