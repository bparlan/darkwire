"""The forecast, kept briefly: what the scheduler would post next (plan P5.4).

It is the real selector on a simulated clock over a copy of the database
(``forecast.py``), which takes seconds on a small server. So it is reused until
something changes that could move a post (``schedule_fingerprint``), and a page may
show the last one at once while the next is worked out (:func:`latest`). What
happened is ``history.py``.
"""

from __future__ import annotations

import asyncio
import time
import weakref
from collections.abc import Callable
from datetime import datetime
from typing import Any

from autonomedia.core.database import schedule_fingerprint
from autonomedia.forecast import DEFAULT_DAYS, forecast

#: Nothing may have changed, but the clock goes on: due times and windows pass.
CACHE_SECONDS = 900.0

_cache: dict[int, tuple[float, dict[str, Any]]] = {}
#: The state of the database each stored forecast was made from.
_made_from: dict[int, str] = {}
#: The last forecast per length, also after a change: shown while a new one runs.
_last: dict[int, dict[str, Any]] = {}
#: Counts ``forget`` calls, so a forecast begun before one is not stored.
_changes = 0


async def future(days: int = DEFAULT_DAYS, *, fresh: bool = False) -> dict[str, Any]:
    """The forecast, reused while nothing that moves a post changed."""
    async with _fill_lock():
        # One fill at a time: concurrent misses would each copy the database
        # and start a child process (audit v2.0 B12).
        now = await asyncio.to_thread(schedule_fingerprint)
        if not fresh and (known := _known(days, now)) is not None:
            return known
        asked_in = _changes
        result = await forecast(days)
        if asked_in == _changes:  # a change since then makes it yesterday's news
            _store(days, now, result)
        return result


def _known(days: int, state: str) -> dict[str, Any] | None:
    cached = _cache.get(days)
    if (
        cached is None
        or time.monotonic() - cached[0] >= CACHE_SECONDS
        or _made_from.get(days, state) != state
    ):
        return None
    return cached[1]


def _store(days: int, state: str, result: dict[str, Any]) -> None:
    _cache[days] = (time.monotonic(), result)
    _made_from[days] = state
    _last[days] = result


async def latest(days: int = DEFAULT_DAYS) -> tuple[dict[str, Any] | None, bool]:
    """The last forecast without waiting, and whether it still holds."""
    state = await asyncio.to_thread(schedule_fingerprint)
    if (known := _known(days, state)) is not None:
        return known, True
    return _last.get(days), False


async def settle(
    days: int, hold: dict[str, Any], save: Callable[[dict[str, str]], None]
) -> dict[str, Any]:
    """The forecast after a move that keeps the other posts where they were.

    ``save`` stores the times it gave them (``forecast.settle``) before the result
    counts as the current one.
    """
    async with _fill_lock():
        asked_in = _changes
        result = await forecast(days, hold=hold)
        if asked_in != _changes:
            return result
        await asyncio.to_thread(save, result["kept"])
        _cache.clear()
        _store(days, await asyncio.to_thread(schedule_fingerprint), result)
        return result


def forget() -> None:
    """Drop the stored forecasts: what posts when has just changed (M40S1)."""
    global _changes
    _changes += 1
    _cache.clear()
    _made_from.clear()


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


__all__ = ["forget", "future", "latest", "recent_picks", "settle"]
