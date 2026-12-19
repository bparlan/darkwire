"""Operator settings rows (the registry reads and writes these)."""

import asyncio
import sqlite3
import time
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.events import insert as _event

_NO_TABLE = "no such table"


def _is_missing_table(error: sqlite3.OperationalError) -> bool:
    """True only for "the table is not created yet"; a locked or broken
    database still raises, instead of silently reading defaults (audit A8)."""
    return _NO_TABLE in str(error)


# --- Saved-settings cache (audit v2.0 E1) ------------------------------------
# Every settings attribute read used to query SQLite, many of them from async
# code on the event loop, where a backup holding ``_db_lock`` stalled the whole
# app. The saved rows are cached: loaded when the connection opens and
# rewritten by every save or reset in this process. Reads on the event-loop
# thread always use the cache; reads elsewhere refresh it at most every
# ``SETTINGS_CACHE_SECONDS``, which picks up changes another process (the CLI)
# made.
SETTINGS_CACHE_SECONDS = 2.0

_cache: dict[str, str] | None = None
_cache_at = 0.0


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _query_all() -> dict[str, str]:
    with _db_lock:
        try:
            rows = get_pool().execute("SELECT key, value FROM settings").fetchall()
        except sqlite3.OperationalError as error:
            if not _is_missing_table(error):
                raise
            return {}
    return {row["key"]: row["value"] for row in rows}


def _refresh() -> dict[str, str]:
    global _cache, _cache_at
    rows = _query_all()
    _cache, _cache_at = rows, time.monotonic()
    return rows


def forget_cache() -> None:
    """Drop the cache; the next read queries SQLite (a new database file)."""
    global _cache, _cache_at
    _cache, _cache_at = None, 0.0


def load_cache(conn: sqlite3.Connection) -> None:
    """Fill the cache from ``conn`` (called once the connection is migrated)."""
    global _cache, _cache_at
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    _cache, _cache_at = {row[0]: row[1] for row in rows}, time.monotonic()


def _saved() -> dict[str, str]:
    if _cache is None:
        get_pool()  # opening the connection loads the cache
    cached = _cache
    if cached is not None and (
        _on_event_loop() or time.monotonic() - _cache_at < SETTINGS_CACHE_SECONDS
    ):
        return cached
    return _refresh()


# --- Settings: operator-tunable values, validated by core.config.registry ---
def read_settings() -> dict[str, str]:
    """Every saved setting as raw JSON text; empty before the first migration."""
    return dict(_saved())


def read_setting(key: str) -> str | None:
    """One saved setting as raw JSON text, or ``None`` when not saved."""
    return _saved().get(key)


def write_settings(
    values: dict[str, str], *, changes: list[dict[str, Any]] | None = None
) -> None:
    """Upsert several settings in one transaction.

    Each of ``changes`` is recorded as a ``settings.changed`` event in the same
    transaction, so a saved value never lacks its event (audit v2.0 F3).
    """
    with _db_lock:
        conn = get_pool()
        with conn:
            conn.executemany(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value, updated_at = excluded.updated_at
                """,
                list(values.items()),
            )
            for change in changes or []:
                _event(conn, "settings.changed", **change)
        _refresh()


def delete_setting(key: str) -> None:
    """Delete one saved setting row and record ``settings.reset`` with it."""
    with _db_lock:
        conn = get_pool()
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        _event(conn, "settings.reset", setting=key)
        conn.commit()
        _refresh()
