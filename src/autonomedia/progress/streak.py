"""The cadence streak: weeks in which something was published (M29S3, plan §9).

It counts outcomes, never app opens, and it has grace: a week the operator
declared a break for, or in which the scheduler was halted, never breaks it.
Weeks run Monday to Sunday in the operator's timezone. There are no reminders.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from autonomedia.core.config import settings

#: Weeks listed with their state, and the furthest back a streak is counted.
STREAK_WEEKS = 12
HISTORY_WEEKS = 104
KEPT, GRACE, MISSED, RUNNING = "kept", "grace", "missed", "running"


def _zone() -> ZoneInfo:
    try:
        return ZoneInfo(settings.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def parse_breaks(entries: tuple[str, ...]) -> tuple[list[tuple[date, date]], list[str]]:
    """``YYYY-MM-DD..YYYY-MM-DD`` entries as date ranges, and the unreadable ones."""
    ranges: list[tuple[date, date]] = []
    ignored: list[str] = []
    for entry in entries:
        try:
            start, end = (
                date.fromisoformat(part.strip()) for part in entry.split("..")
            )
        except ValueError:
            ignored.append(entry)
            continue
        if end < start:
            ignored.append(entry)
            continue
        ranges.append((start, end))
    return ranges, ignored


def _halts(since: datetime, now: datetime) -> list[tuple[datetime, datetime]]:
    """Halt intervals from ``scheduler.halted`` / ``scheduler.resumed`` events."""
    from autonomedia.core import events

    rows = events.recent(
        10_000, kinds=["scheduler.halted", "scheduler.resumed"], since=since
    )
    spans: list[tuple[datetime, datetime]] = []
    started: datetime | None = None
    for row in sorted(rows, key=lambda r: str(r["ts"])):
        at = datetime.fromisoformat(str(row["ts"]))
        if row["kind"] == "scheduler.halted" and started is None:
            started = at
        elif row["kind"] == "scheduler.resumed" and started is not None:
            spans.append((started, at))
            started = None
    if started is not None:
        spans.append((started, now))
    return spans


def _first_kept_monday(today: date) -> date:
    """The first Monday whose whole week still has its events (audit v3.0 D6).

    Retention archives events older than ``events_days``; a week before that
    could not show its halt, so a grace week would read as missed.
    """
    oldest = today - timedelta(days=settings.events_days)
    return oldest + timedelta(days=(7 - oldest.weekday()) % 7)


def streak(now: datetime | None = None) -> dict[str, Any]:
    """The streak now: ``current``, ``best``, the last weeks and ignored breaks.

    Returns:
        ``{"current", "best", "grace_weeks", "weeks": [{"start", "state",
        "posts"}], "ignored_breaks"}``; ``weeks`` is newest first.
    """
    from autonomedia import stats

    zone = _zone()
    current_time = now or datetime.now(UTC)
    today = current_time.astimezone(zone).date()
    this_monday = today - timedelta(days=today.weekday())
    first_monday = max(
        this_monday - timedelta(weeks=HISTORY_WEEKS - 1),
        _first_kept_monday(today),
    )
    window_start = datetime.combine(first_monday, datetime.min.time(), zone)
    published = [
        datetime.fromisoformat(str(row["last_posted_at"])).astimezone(zone).date()
        for row in stats.published_rows(window_start)
    ]
    breaks, ignored = parse_breaks(settings.declared_breaks)
    halts = _halts(window_start, current_time)
    if not published:
        return {
            "current": 0,
            "best": 0,
            "grace_weeks": 0,
            "weeks": [],
            "ignored_breaks": ignored,
        }
    first_post = min(published)
    weeks: list[dict[str, Any]] = []
    monday = this_monday
    while monday >= first_monday and monday + timedelta(days=6) >= first_post:
        sunday = monday + timedelta(days=6)
        posts = sum(1 for day in published if monday <= day <= sunday)
        start = datetime.combine(monday, datetime.min.time(), zone)
        end = start + timedelta(weeks=1)
        if posts:
            state = KEPT
        elif monday == this_monday:
            state = RUNNING
        elif any(
            b_start <= sunday and b_end >= monday for b_start, b_end in breaks
        ) or any(h_start < end and h_end > start for h_start, h_end in halts):
            state = GRACE
        else:
            state = MISSED
        weeks.append({"start": monday.isoformat(), "state": state, "posts": posts})
        monday -= timedelta(weeks=1)
    current = 0
    grace = 0
    for week in weeks:
        if week["state"] == MISSED:
            break
        current += week["state"] == KEPT
        grace += week["state"] == GRACE
    best = run = 0
    for week in reversed(weeks):
        if week["state"] == MISSED:
            run = 0
        else:
            run += week["state"] == KEPT
            best = max(best, run)
    return {
        "current": current,
        "best": best,
        "grace_weeks": grace,
        "weeks": weeks[:STREAK_WEEKS],
        "ignored_breaks": ignored,
    }


__all__ = [
    "GRACE",
    "KEPT",
    "MISSED",
    "RUNNING",
    "STREAK_WEEKS",
    "parse_breaks",
    "streak",
]
