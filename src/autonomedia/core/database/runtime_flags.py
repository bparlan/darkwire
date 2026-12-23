"""Pauses, halts and other runtime flags."""

import json
import sqlite3
from collections.abc import Callable
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.connections import get_connection
from autonomedia.core.database.ideas import get_idea
from autonomedia.core.events import insert as _event


# --- Pause and halt controls ------------------------------------------------
def pause_idea(idea_id: str) -> dict[str, Any] | None:
    """Pause every content of an idea without deleting it."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE ideas SET paused_at = CURRENT_TIMESTAMP WHERE id = ?",
            (idea_id,),
        )
        conn.commit()
        return get_idea(idea_id)


def resume_idea(idea_id: str) -> dict[str, Any] | None:
    """Resume an idea paused at the idea scope."""
    with _db_lock:
        conn = get_pool()
        conn.execute("UPDATE ideas SET paused_at = NULL WHERE id = ?", (idea_id,))
        conn.commit()
        return get_idea(idea_id)


def pause_platform(platform: str) -> dict[str, Any] | None:
    """Pause one platform on the rail; its contents stay approved."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE connections SET paused_at = CURRENT_TIMESTAMP WHERE platform = ?",
            (platform,),
        )
        conn.commit()
        return get_connection(platform)


def resume_platform(platform: str) -> dict[str, Any] | None:
    """Resume a paused platform."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE connections SET paused_at = NULL WHERE platform = ?",
            (platform,),
        )
        conn.commit()
        return get_connection(platform)


def runtime_flag(name: str) -> str | None:
    """Return one persisted runtime flag value, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute("SELECT value FROM runtime_flags WHERE name = ?", (name,))
            .fetchone()
        )
        return row["value"] if row else None


def set_runtime_flag(name: str, value: str) -> None:
    """Persist one runtime flag without a settings reload."""
    with _db_lock:
        conn = get_pool()
        _set_runtime_flag(conn, name, value)
        conn.commit()


def runtime_json(name: str) -> dict[str, Any]:
    """One JSON-object flag, ``{}`` when it is missing or unreadable."""
    try:
        value = json.loads(runtime_flag(name) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def update_runtime_json(
    name: str, change: Callable[[dict[str, Any]], dict[str, Any]]
) -> dict[str, Any]:
    """Read, change and write one JSON-object flag in one transaction.

    ``change`` gets the stored object (``{}`` when missing or unreadable) and
    returns the one to store, which is returned too. ``BEGIN IMMEDIATE`` holds
    SQLite's write lock from the read on, so neither another thread nor the
    CLI or MCP process can save in between (audit v3.0 A2). ``change`` must
    not commit: it may read through other database functions.
    """
    with _db_lock:
        conn = get_pool()
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT value FROM runtime_flags WHERE name = ?", (name,)
        ).fetchone()
        try:
            stored = json.loads(row["value"]) if row else {}
        except ValueError:
            stored = {}
        value = change(stored if isinstance(stored, dict) else {})
        _set_runtime_flag(conn, name, json.dumps(value))
        conn.commit()
        return value


def delete_runtime_flag(name: str) -> bool:
    """Remove one runtime flag; ``True`` when it existed."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute("DELETE FROM runtime_flags WHERE name = ?", (name,))
        conn.commit()
        return bool(cursor.rowcount)


HALT_PREFIX = "halt:"


def halt_flag(platform: str) -> str:
    """The ``runtime_flags`` name of one platform's halt (decision D6)."""
    return f"{HALT_PREFIX}{platform}"


def halt_platform(platform: str, reason: str) -> None:
    """Stop automated publishing on one platform until the operator clears it."""
    set_runtime_flag(halt_flag(platform), reason)


def platform_halts() -> dict[str, str]:
    """Every halted platform and why."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT name, value FROM runtime_flags WHERE name LIKE ? ORDER BY name",
                (f"{HALT_PREFIX}%",),
            )
            .fetchall()
        )
    return {row["name"][len(HALT_PREFIX) :]: row["value"] for row in rows}


def clear_halt(platform: str | None = None) -> None:
    """Clear one platform's halt, or the global halt when ``platform`` is None."""
    name = "halt" if platform is None else halt_flag(platform)
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute("DELETE FROM runtime_flags WHERE name = ?", (name,))
        if cursor.rowcount:
            _event(conn, "scheduler.resumed", platform=platform)
        conn.commit()


def _set_runtime_flag(conn: sqlite3.Connection, name: str, value: str) -> None:
    if name == "halt" or name.startswith(HALT_PREFIX):
        current = conn.execute(
            "SELECT value FROM runtime_flags WHERE name = ?", (name,)
        ).fetchone()
        if current is None or current[0] != value:
            platform = name[len(HALT_PREFIX) :] if name != "halt" else None
            _event(conn, "scheduler.halted", platform=platform, reason=value)
    conn.execute(
        """
        INSERT INTO runtime_flags (name, value, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(name) DO UPDATE SET
            value = excluded.value, updated_at = excluded.updated_at
        """,
        (name, value),
    )
