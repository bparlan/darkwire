"""Operator settings rows (the registry reads and writes these)."""

import sqlite3

from autonomedia.core.database.connection import _db_lock, get_pool

_NO_TABLE = "no such table"


def _is_missing_table(error: sqlite3.OperationalError) -> bool:
    """True only for "the table is not created yet"; a locked or broken
    database still raises, instead of silently reading defaults (audit A8)."""
    return _NO_TABLE in str(error)


# --- Settings: operator-tunable values, validated by core.config.registry ---
def read_settings() -> dict[str, str]:
    """Every saved setting as raw JSON text; empty before the first migration."""
    with _db_lock:
        try:
            rows = get_pool().execute("SELECT key, value FROM settings").fetchall()
        except sqlite3.OperationalError as error:
            if not _is_missing_table(error):
                raise
            return {}
    return {row["key"]: row["value"] for row in rows}


def read_setting(key: str) -> str | None:
    """One saved setting as raw JSON text, or ``None`` when not saved."""
    with _db_lock:
        try:
            row = (
                get_pool()
                .execute("SELECT value FROM settings WHERE key = ?", (key,))
                .fetchone()
            )
        except sqlite3.OperationalError as error:
            if not _is_missing_table(error):
                raise
            return None
    return None if row is None else str(row["value"])


def write_settings(values: dict[str, str]) -> None:
    """Upsert several settings in one transaction."""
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


def delete_setting(key: str) -> None:
    """Delete one saved setting row; a missing key is not an error."""
    with _db_lock:
        conn = get_pool()
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        conn.commit()
