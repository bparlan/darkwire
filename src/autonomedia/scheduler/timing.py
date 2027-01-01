"""Irregular posting times: a post never goes out on the dot (v0.60.0).

Each platform starts a little into every posting window, and the pause between
two posts is a little longer than its minimum, by an amount that differs each
time. The amounts are worked out from the window and the last post, never drawn:
the forecast, the calendar and the scheduler all name the same minute, and a
restart changes nothing. A post with a set time (M40S1) is not touched, and
neither is a platform with a busy day: there every idea's rhythm comes first.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from functools import lru_cache

#: A late start leaves at least this part of the window for posting.
WINDOW_PART = 0.5
#: The first post of a window is at least this long after it opens.
FIRST_MINUTE = timedelta(minutes=1)


#: Irregular times are for a platform that needs at most this part of its day.
CALM_PART = 0.5


def calm_day(need: float, cap: int | None, windows: int) -> bool:
    """Whether a platform needing ``need`` posts a day has time to be irregular.

    A day offers one post per window, and never more than the daily cap.
    """
    room = windows if cap is None else min(cap, windows)
    return need <= CALM_PART * room


def _part(seed: str) -> float:
    """A number from 0 up to 1 that looks random and is always the same."""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / 2**32


def _whole_seconds(span: timedelta) -> timedelta:
    return timedelta(seconds=int(span.total_seconds()))


@lru_cache(maxsize=1024)
def starts_at(
    platform: str, opens: datetime, closes: datetime, spread: timedelta
) -> datetime:
    """When ``platform`` may first post in the window from ``opens`` to ``closes``."""
    longest = min(spread, (closes - opens) * WINDOW_PART)
    if longest <= FIRST_MINUTE:
        return opens
    late = (longest - FIRST_MINUTE) * _part(f"start|{opens.isoformat()}|{platform}")
    return opens + FIRST_MINUTE + _whole_seconds(late)


@lru_cache(maxsize=1024)
def pause_after(last_post: datetime, gap: timedelta, spread: timedelta) -> timedelta:
    """The pause after ``last_post``: ``gap``, and up to as much again."""
    extra = min(spread, gap) * _part(f"pause|{last_post.isoformat()}")
    return gap + _whole_seconds(extra)


__all__ = [
    "CALM_PART",
    "FIRST_MINUTE",
    "WINDOW_PART",
    "calm_day",
    "pause_after",
    "starts_at",
]
