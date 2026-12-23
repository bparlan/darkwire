"""Pacing rules per draft: repeat intervals, due times, lifetimes, gaps."""

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.core.config import settings
from autonomedia.core.idea_kind import (
    LIFETIME_DAYS_LIMIT,
    RECURRING,
    effective_max_gap_days,
)

# Stable jitter keeps a large queue from firing at the same midnight instant.
JITTER_MAX_SECONDS = 900


DEFAULT_COOLDOWN_HOURS = 168.0


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse the two timestamp shapes SQLite writes, as aware UTC."""
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _jitter_seconds(content_id: str) -> int:
    digest = hashlib.sha256(content_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:2], "big") % (2 * JITTER_MAX_SECONDS + 1) - (
        JITTER_MAX_SECONDS
    )


RECURRING_LEAD_DAYS = 3.0

# M36S3: a text the operator kept may go out again, but not soon.
REUSE_AFTER_DAYS = 60
#: Platforms whose rules forbid posting the same text twice.
NO_REUSE_PLATFORMS = frozenset({"x"})


def reuse_from(platform: str, posted_at: str | None) -> datetime | None:
    """When a text posted at ``posted_at`` may go out again; ``None``: never."""
    last = _parse_timestamp(posted_at)
    if platform in NO_REUSE_PLATFORMS or last is None:
        return None
    return last + timedelta(days=REUSE_AFTER_DAYS)


# M38: after a campaign posted, its next post on another platform waits this
# long: one posting day, with room for the windows to move.
SPREAD_HOURS = 20.0


def campaign_waits(
    content: dict[str, Any], interval_days: float, now: datetime
) -> dict[str, datetime]:
    """Until when a campaign holds a recurring row back: ``turn``, ``spread``.

    *Turn*: after another text of the campaign posted on this platform, this one
    waits its share of the interval. *Spread*: after a post on any other
    platform it waits ``SPREAD_HOURS``, or half the time a fast rhythm leaves
    per post. A pair close to its longest gap waits for neither: the promise
    comes first. Only waits still running are returned.
    """
    if content.get("idea_kind") != RECURRING:
        return {}
    slack = slack_days(content, now)
    if slack is not None and slack <= RECURRING_LEAD_DAYS:
        return {}
    share = interval_days / max(1, int(content.get("campaign_texts") or 1))
    platforms = max(1, int(content.get("campaign_platforms") or 1))
    spread = min(SPREAD_HOURS / 24, share / platforms / 2)
    waits = {}
    for name, column, days in (
        ("turn", "turn_posted_at", share),
        ("spread", "spread_posted_at", spread),
    ):
        last = _parse_timestamp(content.get(column))
        if last is not None and now < last + timedelta(days=days):
            waits[name] = last + timedelta(days=days)
    return waits


def pool_sizes(contents: list[dict[str, Any]]) -> dict[str, int]:
    """Ideas in rotation per platform, from approved drafts.

    The pool is the ideas, not their draft rows: reserve variants and spent
    drafts of one idea must not stretch every idea's cadence (the P5.3
    simulation found a 59-day repeat this way).
    """
    ideas: dict[str, set[str]] = {}
    for content in contents:
        if content["paused_at"] is None and content["idea_paused_at"] is None:
            ideas.setdefault(content["platform"], set()).add(content["idea_id"])
    return {platform: len(found) for platform, found in ideas.items()}


def repeat_interval_days(content: dict[str, Any], pool_size: int) -> float:
    """Return the repeat interval for one content at its current cycle count."""
    # ``or`` would turn an explicit 0 into a week; 0 means due next tick.
    cooldown_hours = content.get("cooldown_hours")
    base = (
        DEFAULT_COOLDOWN_HOURS if cooldown_hours is None else float(cooldown_hours)
    ) / 24
    soft_pool = float(settings.sched_soft_pool)
    stretch = max(1.0, pool_size / soft_pool)
    cycles = max(1, int(content.get("published_count") or 0))
    interval = base * stretch * (2 ** min(cycles - 1, 4))
    interval = min(interval, settings.sched_max_interval_days)
    gap = effective_max_gap_days(
        {"kind": content.get("idea_kind"), "max_gap_days": content.get("max_gap_days")}
    )
    if gap is not None:
        # D2: a recurring idea's cadence never outruns its promise; it comes
        # due RECURRING_LEAD_DAYS before the longest gap closes.
        interval = min(interval, max(gap - RECURRING_LEAD_DAYS, gap / 2))
    return float(interval)


def next_due(content: dict[str, Any], now: datetime) -> datetime:
    """Return the next eligible instant; a never-published content is due now."""
    count = int(content.get("published_count") or 0)
    if count == 0:
        return now
    last = _parse_timestamp(content.get("last_published_at"))
    if last is None:
        return now
    jitter = timedelta(seconds=_jitter_seconds(str(content["id"])))
    interval = timedelta(days=repeat_interval_days(content, int(content["pool_size"])))
    return last + interval + jitter


def lifetime_expires_at(content: dict[str, Any]) -> datetime | None:
    """When an idea's repeat window closes; ``None`` is evergreen.

    The clock starts at the idea's first published appearance, not at
    approval, so a draft waiting for review cannot burn its window. A stored
    value past ``LIFETIME_DAYS_LIMIT`` (or not finite) is clamped to it, so one
    bad row can never overflow and break every schedule view.
    """
    days = content.get("lifetime_days")
    first = _parse_timestamp(content.get("idea_first_published_at"))
    if days is None or first is None:
        return None
    window = float(days)
    if not window <= LIFETIME_DAYS_LIMIT:  # also catches NaN
        window = LIFETIME_DAYS_LIMIT
    return first + timedelta(days=window)


def _in_window(publish: dict[str, Any], now: datetime, hours: float) -> bool:
    at = _parse_timestamp(publish.get("last_posted_at"))
    return at is not None and at >= now - timedelta(hours=hours)


def _json_days(days: float | None) -> float | str | None:
    """Overdue days as JSON: ``inf`` (never shown) becomes ``"never shown"``."""
    if days is None:
        return None
    return "never shown" if days == float("inf") else round(days, 2)


def overdue_days(content: dict[str, Any], now: datetime) -> float | None:
    """Days a recurring pair is past its longest gap; ``None`` when not overdue.

    A recurring idea never shown on the platform is overdue (``inf``): it owes
    its first appearance. One-shot ideas are never overdue.
    """
    gap = effective_max_gap_days(
        {"kind": content.get("idea_kind"), "max_gap_days": content.get("max_gap_days")}
    )
    if gap is None:
        return None
    last = _parse_timestamp(content.get("pair_last_published_at"))
    if last is None:
        return float("inf")
    since = (now - last).total_seconds() / 86400
    return since - gap if since >= gap else None


def slack_days(content: dict[str, Any], now: datetime) -> float | None:
    """Days left before a recurring pair breaks its longest gap.

    ``None`` for a one-shot idea or a pair never shown (that one is already
    overdue); negative once overdue.
    """
    gap = effective_max_gap_days(
        {"kind": content.get("idea_kind"), "max_gap_days": content.get("max_gap_days")}
    )
    last = _parse_timestamp(content.get("pair_last_published_at"))
    if gap is None or last is None:
        return None
    return round(gap - (now - last).total_seconds() / 86400, 3)
