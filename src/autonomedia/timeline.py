"""The timeline (plan P5.4): what happened, now, and what would happen next.

The past side reads the event log: posts and their outcomes, halts, wakes and
review decisions. The future side is the forecast (``forecast.py``): the real
selector on a simulated clock over a copy of the database. Both are plain
reads; the forecast is cached briefly because it copies the database.
"""

from __future__ import annotations

import asyncio
import time
import weakref
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.core import events
from autonomedia.forecast import DEFAULT_DAYS, forecast

PAST_KINDS = (
    "publish.published",
    "publish.failed",
    "publish.needs_review",
    "publish.needs_auth",
    "publish.interrupted",
    "publish.link_recorded",
    "scheduler.halted",
    "scheduler.resumed",
    "scheduler.woke",
    "content.rejected",
    "rewrite.generated",
    "idea.archived",
    "idea.edited",
)
PAST_LIMIT = 300
CACHE_SECONDS = 120.0

_cache: dict[int, tuple[float, dict[str, Any]]] = {}
#: Counts ``forget`` calls, so a forecast begun before one is not stored.
_changes = 0


def past(days: int, now: datetime | None = None) -> list[dict[str, Any]]:
    """Timeline events of the last ``days``, newest first, with a summary."""
    current = now or datetime.now(UTC)
    found = events.recent(
        PAST_LIMIT, kinds=PAST_KINDS, since=current - timedelta(days=days)
    )
    return [
        {**event, "summary": events.KINDS[event["kind"]].summary} for event in found
    ]


async def future(days: int = DEFAULT_DAYS, *, fresh: bool = False) -> dict[str, Any]:
    """The forecast, reused for ``CACHE_SECONDS`` unless ``fresh``."""
    async with _fill_lock():
        # One fill at a time: concurrent misses would each copy the database
        # and start a child process (audit v2.0 B12).
        cached = _cache.get(days)
        if cached and not fresh and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
        asked_in = _changes
        result = await forecast(days)
        if asked_in == _changes:  # a change since then makes it yesterday's news
            _cache[days] = (time.monotonic(), result)
        return result


def forget() -> None:
    """Drop the stored forecasts: what posts when has just changed (M40S1)."""
    global _changes
    _changes += 1
    _cache.clear()


def recent_picks(max_age_seconds: float, now: datetime) -> list[dict[str, Any]] | None:
    """Posts still ahead in the newest forecast, if it is young enough.

    For the left panel, which polls often and must not start a forecast.
    """
    fresh = [
        (at, result)
        for at, result in _cache.values()
        if time.monotonic() - at < max_age_seconds
    ]
    if not fresh:
        return None
    _, newest = max(fresh, key=lambda entry: entry[0])
    return [
        pick for pick in newest["picks"] if datetime.fromisoformat(pick["at"]) >= now
    ]


_fill_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


def _fill_lock() -> asyncio.Lock:
    """The running loop's forecast-fill lock (tests run several loops)."""
    loop = asyncio.get_running_loop()
    lock = _fill_locks.get(loop)
    if lock is None:
        lock = _fill_locks[loop] = asyncio.Lock()
    return lock


__all__ = ["PAST_KINDS", "forget", "future", "past", "recent_picks"]
