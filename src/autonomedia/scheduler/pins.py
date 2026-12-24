"""Posts at a time of the operator's choosing (M40S1).

A draft with ``pinned_at`` waits until that time and then goes first. The time
is the operator's word against the rhythm: the repeat interval, a campaign's
turns, the link window and the posting windows do not hold it back. What
protects an account does: daily caps, minimum gaps, halts, sessions, images,
the veto window and the rule against the same words twice.

A time that could not be kept (the computer slept, the gap was closed) lapses
after ``PIN_GRACE``; from then on the draft is an ordinary one again.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from autonomedia.scheduler.pacing import _parse_timestamp

#: How long after its time a post may still go out as asked.
PIN_GRACE = timedelta(hours=2)

AHEAD = "ahead"
NOW = "now"
MISSED = "missed"

PIN_REASON = "set for its own time"
KEPT_FREE_REASON = "kept free for a post with a set time"


def pin_time(content: dict[str, Any]) -> datetime | None:
    """The time the operator set for this draft, if any."""
    return _parse_timestamp(content.get("pinned_at"))


def pin_phase(content: dict[str, Any], now: datetime) -> str | None:
    """``ahead``, ``now`` or ``missed``; ``None`` without a set time."""
    at = pin_time(content)
    if at is None or int(content.get("published_count") or 0) > 0:
        return None
    if now < at:
        return AHEAD
    return NOW if now < at + PIN_GRACE else MISSED


def in_the_way(
    row: dict[str, Any],
    pin: dict[str, Any],
    now: datetime,
    *,
    gap: timedelta,
    global_gap: timedelta,
    cap: int | None,
    posted: list[datetime],
) -> bool:
    """Whether posting ``row`` now would keep ``pin`` from its time.

    ``posted`` holds the pin's platform's posts of the last 24 hours and ``cap``
    its daily limit. The pinned idea's other drafts for that platform wait too:
    moving a post means "then, not now".
    """
    at = pin_time(pin)
    if at is None or at <= now:
        return False
    ahead = at - now
    if ahead < global_gap:
        return True
    if row["platform"] != pin["platform"]:
        return False
    if row["idea_id"] == pin["idea_id"] or ahead < gap:
        return True
    day = timedelta(hours=24)
    if cap is None or ahead >= day:
        return False
    # A post exactly a day before counts too, as it does for the daily limit.
    still_counted = sum(1 for post in posted if post >= at - day)
    return still_counted + 1 >= cap


__all__ = [
    "AHEAD",
    "KEPT_FREE_REASON",
    "MISSED",
    "NOW",
    "PIN_GRACE",
    "PIN_REASON",
    "in_the_way",
    "pin_phase",
    "pin_time",
]
