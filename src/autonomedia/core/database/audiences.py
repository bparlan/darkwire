"""Audience prompts per platform and their earlier versions (M49).

Rows are only added: the newest one of a platform counts, and an empty one
means that the platform has none.
"""

from __future__ import annotations

from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.events import insert as _event

AUDIENCE_MAX_CHARS = 400


class BadAudience(ValueError):
    """The text is longer than an audience may be."""


def audience_versions() -> dict[str, list[dict[str, Any]]]:
    """Every saved version per platform, newest first."""
    with _db_lock:
        rows = (
            get_pool()
            .execute("SELECT id, platform, text, saved_at FROM audiences ORDER BY id")
            .fetchall()
        )
    found: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        found.setdefault(row["platform"], []).insert(0, dict(row))
    return found


def saved_audiences() -> dict[str, str]:
    """The audience of each platform that has one."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT platform, text FROM audiences WHERE text != '' AND id IN "
                "(SELECT MAX(id) FROM audiences GROUP BY platform)"
            )
            .fetchall()
        )
    return {row["platform"]: row["text"] for row in rows}


def save_audience(platform: str, text: str) -> bool:
    """Save a platform's audience; an empty one turns it off.

    Returns ``False`` when it already is what was given: no version is added.

    Raises:
        BadAudience: it is longer than ``AUDIENCE_MAX_CHARS``.
    """
    clean = " ".join(text.split())
    if len(clean) > AUDIENCE_MAX_CHARS:
        raise BadAudience(f"at most {AUDIENCE_MAX_CHARS} characters")
    with _db_lock:
        if saved_audiences().get(platform, "") == clean:
            return False
        conn = get_pool()
        conn.execute(
            "INSERT INTO audiences (platform, text) VALUES (?, ?)", (platform, clean)
        )
        _event(conn, "audience.saved", platform=platform, on=bool(clean))
        conn.commit()
    return True


__all__ = [
    "AUDIENCE_MAX_CHARS",
    "BadAudience",
    "audience_versions",
    "save_audience",
    "saved_audiences",
]
