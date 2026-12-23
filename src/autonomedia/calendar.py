"""The Calendar: the coming days, one row per posting window (M40S1).

The posts are the forecast's (``forecast.py``: the real selector on a simulated
clock), so the page shows what the scheduler would do, set times included. What
is approved but not in these days waits below the grid, and a set time that
cannot be kept says why. Moving a post only sets ``contents.pinned_at``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from autonomedia import timeline
from autonomedia.core import windows
from autonomedia.core.config import registry, settings
from autonomedia.core.database import set_pinned_at
from autonomedia.core.timeutil import local_zone, parse_utc
from autonomedia.forecast import DEFAULT_DAYS, MAX_DAYS
from autonomedia.scheduler import pins, schedule_view

DAYS_SHOWN = DEFAULT_DAYS
WEEKS = MAX_DAYS // DAYS_SHOWN
#: Approved texts listed below the grid at most.
WAITING_LIMIT = 60
#: Rows of the grid when there are no posting windows.
PARTS_OF_DAY = "06:00-12:00, 12:00-18:00, 18:00-00:00, 00:00-06:00"


class BadTime(ValueError):
    """The time is unreadable, past, or further ahead than the Calendar shows."""


def parse_local(text: str, now: datetime) -> datetime:
    """A time the operator wrote, as UTC; without an offset it is local time.

    Raises:
        BadTime: see the class.
    """
    try:
        at = datetime.fromisoformat(text.strip())
    except ValueError:
        raise BadTime("write the time as YYYY-MM-DDTHH:MM") from None
    if at.tzinfo is None:
        at = at.replace(tzinfo=local_zone())
    at = at.astimezone(UTC)
    if at <= now:
        raise BadTime("that time has passed")
    if at > now + timedelta(days=MAX_DAYS):
        raise BadTime(f"choose a time within the next {MAX_DAYS} days")
    return at


def set_time(
    content_id: str, at: str | None, now: datetime | None = None
) -> dict[str, Any] | None:
    """Set an approved draft's time, or clear it; ``None`` for an unknown draft.

    Raises:
        BadTime: the time cannot be used.
        NotSchedulable: the draft would never post.
    """
    current = now or datetime.now(UTC)
    result = set_pinned_at(content_id, parse_local(at, current) if at else None)
    if result is not None:
        timeline.forget()  # every page's next posts follow the new time
    return result


def restore_time(content_id: str, before: str | None) -> dict[str, Any] | None:
    """Undo: put back the time a draft had, also one that has passed by now.

    Raises:
        BadTime: ``before`` is not a time.
        NotSchedulable: the draft would never post.
    """
    at = parse_utc(before)
    if before and at is None:
        raise BadTime("that is not a time")
    result = set_pinned_at(content_id, at)
    timeline.forget()
    return result


@dataclass(frozen=True)
class Cell:
    """One posting window on one day."""

    day: date
    opens: datetime
    closes: datetime


def _grid(now: datetime, week: int) -> tuple[list[date], list[str], list[list[Cell]]]:
    """The days, and per posting window its label and one cell a day."""
    zone = local_zone()
    spans = sorted(
        windows.parse(settings.posting_windows) or windows.parse(PARTS_OF_DAY)
    )

    def cell(day: date, start: time, end: time) -> Cell:
        last = day + timedelta(days=1) if end <= start else day
        return Cell(
            day,
            datetime.combine(day, start, zone).astimezone(UTC),
            datetime.combine(last, end, zone).astimezone(UTC),
        )

    first = now.astimezone(zone).date()
    yesterday = first - timedelta(days=1)
    if any(cell(yesterday, *span).closes > now for span in spans):
        first = yesterday  # after midnight, last night's window is still open
    first += timedelta(days=week * DAYS_SHOWN)
    days = [first + timedelta(days=n) for n in range(DAYS_SHOWN)]
    labels = [f"{start:%H:%M}–{end:%H:%M}" for start, end in spans]
    return days, labels, [[cell(day, *span) for day in days] for span in spans]


def _place(at: datetime, rows: list[list[Cell]]) -> dict[str, Any]:
    """The day and row of an instant; ``row`` is ``None`` outside every window."""
    for index, cells in enumerate(rows):
        for cell in cells:
            if cell.opens <= at < cell.closes:
                return {"row": index, "day": cell.day.isoformat()}
    return {"row": None, "day": at.astimezone(local_zone()).date().isoformat()}


def _queue_entry(row: dict[str, Any]) -> dict[str, Any]:
    keys = ("content_id", "idea_id", "idea_topic", "platform", "body")
    return {key: row[key] for key in keys} | {
        "pinned_at": row["pinned_at"],
        "pin": row["pin"],
        "next_due": row["next_due"],
        "why": row["blocked_reason"],
    }


async def payload(
    week: int = 0, now: datetime | None = None, *, fresh: bool = False
) -> dict[str, Any]:
    """The grid of ``week`` (0: from today) with its posts, and what waits.

    ``waiting`` are approved texts the forecast leaves out of the days it covers;
    ``stuck`` are posts with a set time that something other than time stops.
    """
    from autonomedia.engagement import store

    current = now or datetime.now(UTC)
    ahead = await timeline.future((week + 1) * DAYS_SHOWN, fresh=fresh)
    view = await asyncio.to_thread(schedule_view, current)
    done = await asyncio.to_thread(store.posts_with_metrics, 1)
    days, labels, rows = _grid(current, week)
    shown = {day.isoformat() for day in days}
    queue = {row["content_id"]: row for row in view["rows"]}

    posts = []
    for pick in ahead["picks"]:
        row = queue.get(pick["content_id"], {})
        posts.append(
            {
                "content_id": pick["content_id"],
                "idea_id": pick["idea_id"],
                "idea_topic": pick["idea_topic"],
                "platform": pick["platform"],
                "at": pick["at"],
                "body": row.get("body") or pick["excerpt"],
                "pinned_at": row.get("pinned_at") if pick["pinned"] else None,
                "done": False,
                "url": None,
                **_place(datetime.fromisoformat(pick["at"]), rows),
            }
        )
    for post in done:
        at = parse_utc(post["posted_at"])
        if at is not None:
            posts.append(
                {
                    "content_id": None,
                    "idea_id": post["idea_id"],
                    "idea_topic": None,
                    "platform": post["platform"],
                    "at": at.isoformat(),
                    "body": post["text"],
                    "pinned_at": None,
                    "done": True,
                    "url": post["url"],
                    **_place(at, rows),
                }
            )
    planned = {pick["content_id"] for pick in ahead["picks"]}
    left = [
        row
        for row in view["rows"]
        if row["content_id"] not in planned and not row["published_count"]
    ]
    return {
        "now": current.isoformat(),
        "timezone": str(local_zone()),
        "mode": registry.get("scheduler_mode"),
        "publish_enabled": settings.publish_enabled,
        "week": week,
        "weeks": WEEKS,
        "days": [day.isoformat() for day in days],
        "always": not windows.parse(settings.posting_windows),
        "rows": [
            {
                "label": label,
                "cells": [
                    {
                        "day": cell.day.isoformat(),
                        "opens": cell.opens.isoformat(),
                        "closes": cell.closes.isoformat(),
                    }
                    for cell in cells
                ],
            }
            for label, cells in zip(labels, rows, strict=True)
        ],
        "posts": sorted(
            (post for post in posts if post["day"] in shown), key=lambda p: p["at"]
        ),
        "waiting": [
            _queue_entry(row)
            for row in left
            if row["state"] in ("ready", "waiting")
            and row["pin"] in (None, pins.MISSED)
        ][:WAITING_LIMIT],
        "stuck": [
            _queue_entry(row) for row in left if row["pin"] in (pins.AHEAD, pins.NOW)
        ],
        "gaps": {
            "platform_minutes": settings.sched_min_gap_minutes,
            "global_minutes": settings.sched_global_gap_minutes,
        },
        "last_day": (current + timedelta(days=MAX_DAYS)).isoformat(),
    }


__all__ = ["BadTime", "parse_local", "payload", "restore_time", "set_time"]
