"""Shared clock helpers: timestamp parsing, the operator's zone, heartbeat age.

SQLite writes two timestamp shapes into the same columns (``YYYY-MM-DD
HH:MM:SS`` from ``CURRENT_TIMESTAMP`` and ISO-8601 with an offset from
Python), so every reader parses both and treats a naive value as UTC.

``scheduler._parse_timestamp``, ``stats._parse`` and ``publish._age_seconds``
keep their own small variants on purpose: each normalises its input a little
differently (stripping whitespace, rewriting ``Z``, replacing spaces), and the
step 3 refactor moves code without changing what any reader accepts.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from autonomedia.core.config import settings

#: Slack on top of two scheduler ticks before a silent heartbeat counts as
#: stale; one publish attempt can hold a tick that long.
HEARTBEAT_GRACE_SECONDS = 180


def parse_utc(value: Any) -> datetime | None:
    """Parse a stored timestamp as an aware datetime; ``None`` when unusable.

    Args:
        value: a SQLite or ISO-8601 timestamp (any object; ``str()`` is used).

    Returns:
        The instant, with UTC assumed for a naive value, or ``None`` for an
        empty or unparseable value.

    Example:
        >>> parse_utc("2026-12-19 10:00:00").isoformat()
        '2026-12-19T10:00:00+00:00'
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def local_zone() -> ZoneInfo:
    """The operator's configured time zone, or UTC when the setting is invalid."""
    try:
        return ZoneInfo(settings.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def heartbeat_is_stale(age_seconds: float, tick_seconds: float) -> bool:
    """Whether a heartbeat this old means the scheduler loop has gone silent.

    Args:
        age_seconds: seconds since the last heartbeat.
        tick_seconds: the configured scheduler tick.

    Returns:
        ``True`` once the beat is older than two ticks plus
        ``HEARTBEAT_GRACE_SECONDS``.
    """
    return age_seconds > 2 * tick_seconds + HEARTBEAT_GRACE_SECONDS
