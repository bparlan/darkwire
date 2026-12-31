"""Posting windows (plan P5.1, D5): when the scheduler may publish.

Windows are local times in the ``timezone`` setting, written
``HH:MM-HH:MM`` and separated by commas, for example the default
``09:00-11:00, 13:00-14:00, 18:00-20:00, 23:00-01:00``. A window may cross
midnight (``23:00-01:00``). ``any`` (or empty) means no windows: always open.

Missed windows are skipped, never made up: outside a window nothing is due,
and when the next one opens the normal caps and gaps apply, so there is no
catch-up burst. Daylight saving is handled by ``zoneinfo``: a window is a wall
clock time on each local day.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT = "09:00-11:00, 13:00-14:00, 18:00-20:00, 23:00-01:00"

_ONE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})\s*$")

Window = tuple[time, time]


ANY = frozenset({"any", "always", "anytime"})


def parse(text: str) -> list[Window]:
    """Windows from ``HH:MM-HH:MM, ...``; raise ``ValueError`` naming the bad one.

    ``any`` (or an empty value) is no windows: always open.
    """
    windows: list[Window] = []
    if text.strip().lower() in ANY:
        return windows
    for part in (piece for piece in text.split(",") if piece.strip()):
        match = _ONE.match(part)
        if match is None:
            raise ValueError(f"'{part.strip()}' is not HH:MM-HH:MM")
        h1, m1, h2, m2 = (int(group) for group in match.groups())
        if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
            raise ValueError(f"'{part.strip()}' is not a time of day")
        start, end = time(h1, m1), time(h2, m2)
        if start == end:
            raise ValueError(f"'{part.strip()}' is empty")
        windows.append((start, end))
    return windows


def canonical(text: str) -> str:
    """The stored form: validated, zero-padded, ``, ``-separated; or ``any``."""
    windows = parse(text)
    return ", ".join(f"{s:%H:%M}-{e:%H:%M}" for s, e in windows) if windows else "any"


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _spans(
    windows: list[Window], day: date, zone: ZoneInfo
) -> list[tuple[datetime, datetime]]:
    """Each window opening on ``day`` as aware UTC instants."""
    spans = []
    for start, end in windows:
        opens = datetime.combine(day, start, zone)
        closes_day = day + timedelta(days=1) if end <= start else day
        closes = datetime.combine(closes_day, end, zone)
        spans.append((opens.astimezone(UTC), closes.astimezone(UTC)))
    return spans


def state(now: datetime, text: str, timezone: str) -> dict[str, Any]:
    """Whether a window is open at ``now``, when it closes, when the next opens.

    With no windows it is always open (``always``). ``span`` is the open window,
    or else the next one, from start to end; ``per_day`` counts the windows.
    Instants are aware UTC.
    """
    windows = parse(text)
    if not windows:
        return {
            "always": True,
            "open": True,
            "closes_at": None,
            "opens_at": None,
            "span": None,
            "per_day": 0,
        }
    zone = _zone(timezone)
    local_day = now.astimezone(zone).date()
    spans = sorted(
        span
        for offset in (-1, 0, 1, 2)
        for span in _spans(windows, local_day + timedelta(days=offset), zone)
    )
    current = next((span for span in spans if span[0] <= now < span[1]), None)
    upcoming = next(span for span in spans if span[0] > now)
    return {
        "always": False,
        "open": current is not None,
        "closes_at": current[1] if current else None,
        "opens_at": upcoming[0],
        "span": current or upcoming,
        "per_day": len(windows),
    }


def closed_between(start: datetime, end: datetime, text: str, timezone: str) -> int:
    """How many windows opened and closed entirely between two instants."""
    windows = parse(text)
    if not windows or end <= start:
        return 0
    zone = _zone(timezone)
    first = start.astimezone(zone).date() - timedelta(days=1)
    days = (end.astimezone(zone).date() - first).days + 1
    return sum(
        1
        for offset in range(days)
        for opens, closes in _spans(windows, first + timedelta(days=offset), zone)
        if start <= opens and closes <= end
    )


__all__ = ["ANY", "DEFAULT", "canonical", "closed_between", "parse", "state"]
