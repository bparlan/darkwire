"""The Calendar: the coming days, one row per posting window (M40S1).

The posts are the forecast's (``forecast.py``: the real selector on a simulated
clock), so the page shows what the scheduler would do, set times included. What
is approved but not in these days waits below the grid, and a set time that
cannot be kept says why. Moving a post only sets ``contents.pinned_at``; the other
posts stay where they were shown, unless the moved one takes their place.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from autonomedia import timeline
from autonomedia.core import windows
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    NotSchedulable,
    get_content,
    get_idea,
    runtime_json,
    set_pinned_at,
    update_runtime_json,
)
from autonomedia.core.timeutil import local_zone, parse_utc
from autonomedia.forecast import DEFAULT_DAYS, MAX_DAYS, slot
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


#: Posts that only keep their place after a move, with the time they got for it.
#: The operator did not choose it, so the next move may take it away again.
KEPT_FLAG = "calendar_kept"


def kept_in_place() -> dict[str, str]:
    """The posts that keep their place softly: content id and time."""
    found = {}
    for key, at in runtime_json(KEPT_FLAG).items():
        row = get_content(key)
        if row is not None and at and row.get("pinned_at") == at:
            found[key] = str(at)  # a time set since then is the operator's
    return found


def _before(result: dict[str, Any], soft: dict[str, str]) -> dict[str, Any]:
    key = result["content_id"]
    return {"content_id": key, "at": result["before"], "kept": key in soft}


async def move(
    content_id: str, at: str | None, shown: dict[str, str], week: int = 0
) -> dict[str, Any] | None:
    """Set a post's time, or clear it, and leave the others where they were shown.

    ``shown`` has the time each planned post had on the page. ``None`` for an
    unknown draft; otherwise the week as :func:`payload` gives it, with ``undo``
    (the times to put back) and ``displaced`` (posts that had to go elsewhere).

    Raises:
        BadTime: the time cannot be used.
        NotSchedulable: the draft would never post.
    """
    soft = await asyncio.to_thread(kept_in_place)
    result = await asyncio.to_thread(set_time, content_id, at)
    if result is None:
        return None
    undo = [_before(result, soft)]
    others = {key: when for key, when in soft.items() if key != content_id}

    def save(kept: dict[str, str]) -> None:
        now: dict[str, Any] = {}
        for key in others.keys() | kept.keys():
            with suppress(NotSchedulable):  # posted or replaced in the meantime
                done = set_pinned_at(key, parse_utc(kept.get(key)))
                if done is None:
                    continue
                if done["pinned_at"]:
                    now[key] = done["pinned_at"]
                if done["pinned_at"] != done["before"]:
                    undo.append(_before(done, soft))
        update_runtime_json(KEPT_FLAG, lambda _: now)

    ahead = await timeline.settle(
        (week + 1) * DAYS_SHOWN,
        {"moved": content_id, "shown": shown, "soft": sorted(others)},
        save,
    )
    return {
        **await payload(week),
        "undo": undo,
        "displaced": await asyncio.to_thread(
            _displaced, {k: v for k, v in shown.items() if k != content_id}, ahead
        ),
    }


def _displaced(shown: dict[str, str], ahead: dict[str, Any]) -> list[dict[str, Any]]:
    """The posts whose day or window changed: what, and where it goes now."""
    now = {pick["content_id"]: pick for pick in ahead["picks"]}
    found = []
    for key, before in shown.items():
        pick = now.get(key)
        if pick is not None and slot(pick["at"]) == slot(before):
            continue
        row = get_content(key)
        if row is not None:
            found.append(
                {
                    "content_id": key,
                    "idea_topic": (get_idea(row["idea_id"]) or {}).get("topic"),
                    "platform": row["platform"],
                    "at": pick["at"] if pick else None,
                }
            )
    return found


async def undo_move(times: list[dict[str, Any]], week: int = 0) -> dict[str, Any]:
    """Put back every time a move changed; returns the week.

    Raises:
        BadTime, NotSchedulable: as :func:`restore_time`.
    """
    for entry in times:
        with suppress(NotSchedulable):
            await asyncio.to_thread(restore_time, entry["content_id"], entry["at"])
    again = {
        entry["content_id"]: entry["at"] if entry.get("kept") else None
        for entry in times
    }
    await asyncio.to_thread(
        update_runtime_json,
        KEPT_FLAG,
        lambda now: {key: at for key, at in {**now, **again}.items() if at},
    )
    return await payload(week)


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
    week: int = 0,
    now: datetime | None = None,
    *,
    fresh: bool = False,
    quick: bool = False,
) -> dict[str, Any]:
    """The grid of ``week`` (0: from today) with its posts, and what waits.

    ``quick`` answers at once from the last forecast; ``stale`` then says that a
    newer one has to be asked for.

    ``waiting`` are approved texts the forecast leaves out of the days it covers;
    ``stuck`` are posts with a set time that something other than time stops.
    """
    from autonomedia.engagement import store

    current = now or datetime.now(UTC)
    length = (week + 1) * DAYS_SHOWN
    ahead, stale = None, False
    if quick and not fresh:
        ahead, holds = await timeline.latest(length)
        stale = not holds
    if ahead is None:
        ahead, stale = await timeline.future(length, fresh=fresh), False
    view = await asyncio.to_thread(schedule_view, current)
    done = await asyncio.to_thread(store.posts_with_metrics, 1)
    soft = await asyncio.to_thread(kept_in_place)
    days, labels, rows = _grid(current, week)
    shown = {day.isoformat() for day in days}
    queue = {row["content_id"]: row for row in view["rows"]}

    posts = []
    for pick in ahead["picks"]:
        row = queue.get(pick["content_id"], {})
        if stale and (not row or row["published_count"] or row["paused"]):
            continue  # gone since the last forecast
        posts.append(
            {
                "content_id": pick["content_id"],
                "idea_id": pick["idea_id"],
                "idea_topic": pick["idea_topic"],
                "platform": pick["platform"],
                "at": pick["at"],
                "body": row.get("body") or pick["excerpt"],
                "pinned_at": row.get("pinned_at")
                if pick["pinned"] and pick["content_id"] not in soft
                else None,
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
        "stale": stale,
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
            and (row["pin"] in (None, pins.MISSED) or row["content_id"] in soft)
        ][:WAITING_LIMIT],
        "stuck": [
            _queue_entry(row)
            for row in left
            if row["pin"] in (pins.AHEAD, pins.NOW) and row["content_id"] not in soft
        ],
        "gaps": {
            "platform_minutes": settings.sched_min_gap_minutes,
            "global_minutes": settings.sched_global_gap_minutes,
        },
        "caps": settings.sched_platform_caps,
        "last_day": (current + timedelta(days=MAX_DAYS)).isoformat(),
    }


__all__ = [
    "BadTime",
    "move",
    "parse_local",
    "payload",
    "restore_time",
    "set_time",
    "undo_move",
]
