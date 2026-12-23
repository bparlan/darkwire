"""Who posts next (plan P5.2): overdue first, then seeded turn-taking."""

import hashlib
from datetime import UTC, datetime
from typing import Any

from autonomedia.core.timeutil import local_zone
from autonomedia.scheduler.pacing import RECURRING_LEAD_DAYS
from autonomedia.scheduler.pins import NOW, pin_time


def turn_seed(day: str, platform: str) -> str:
    """D4: the day's seed for one platform's turn order (logged with a decision)."""
    return f"{day}:{platform}"


def _turn_key(seed: str, content_id: str) -> str:
    """A content's place in the seeded shuffle: stable all day, new each day."""
    return hashlib.sha256(f"{seed}:{content_id}".encode()).hexdigest()


def rank_eligible(
    rows: list[dict[str, Any]],
    platform_last: dict[str, datetime],
    now: datetime,
) -> None:
    """Rank the eligible rows in place (plan P5.2): who posts next.

    0. A post whose set time has come (M40S1), the earliest time first.
    1. Overdue recurring pairs, most overdue first (never shown first).
    2. Recurring pairs at risk: within ``RECURRING_LEAD_DAYS`` of their
       longest gap, least time left first. Without this tier a busy
       platform (more due pairs than its daily cap) leaves the pick to the
       shuffle, and an unlucky pair can lose every draw until it is late.
    3. Then turn-taking: the platform that posted longest ago (or never) goes
       first, and within it ideas follow the day's seeded shuffle
       (``turn_seed``: local date and platform), so the order varies daily
       but is reproducible.
    Caps, gaps and windows already decided eligibility; ranking never
    overrides them.
    """
    day = now.astimezone(local_zone()).date().isoformat()
    epoch = datetime.min.replace(tzinfo=UTC)
    eligible = [row for row in rows if row["eligible"]]
    for row in eligible:
        row["turn_seed"] = turn_seed(day, row["platform"])

    def urgency(row: dict[str, Any]) -> tuple[int, float]:
        if row.get("pin") == NOW:
            at = pin_time(row)
            return -1, at.timestamp() if at else 0.0
        days = row["overdue_days"]
        if days is not None:
            return 0, -(float("inf") if days == "never shown" else float(days))
        slack = row.get("slack_days")
        if slack is not None and slack <= RECURRING_LEAD_DAYS:
            return 1, float(slack)
        return 2, 0.0

    eligible.sort(
        key=lambda row: (
            urgency(row),
            platform_last.get(row["platform"], epoch),
            _turn_key(row["turn_seed"], row["content_id"]),
        )
    )
    for position, row in enumerate(eligible, start=1):
        row["rank"] = position


def select_next(view: dict[str, Any]) -> dict[str, Any] | None:
    """Pick the first-ranked eligible row (P5.2); ``None`` when nothing is due.

    A row stepping aside after a refused publish is not eligible in the view
    itself (audit D4), so every reader of the view picks what the tick picks.
    """
    return next((row for row in view["rows"] if row["eligible"]), None)
