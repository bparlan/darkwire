"""Per-platform connection rows (handle, status, last check)."""

from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool


# --- Connections: the session-plane roster ----------------------------------
# ``status`` is a cache of the last derived value; the authoritative status is
# derived from ``<profile>/session.json`` by ``browser.session`` on every read.
def upsert_connection(
    platform: str,
    profile_path: str,
    status: str = "uninitialized",
    last_check: str | None = None,
) -> None:
    """Create or update one platform's connection record."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            """
            INSERT INTO connections (platform, profile_path, status, last_check)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(platform) DO UPDATE SET
                profile_path = excluded.profile_path,
                status = excluded.status,
                last_check = excluded.last_check
            """,
            (platform, profile_path, status, last_check),
        )
        conn.commit()


def get_connection(platform: str) -> dict[str, Any] | None:
    """Return one platform's connection record, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT platform, profile_path, status, last_check, paused_at "
                "FROM connections WHERE platform = ?",
                (platform,),
            )
            .fetchone()
        )
        return dict(row) if row else None


def list_connections() -> list[dict[str, Any]]:
    """Return every connection record ordered by platform."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT platform, profile_path, status, last_check, paused_at "
                "FROM connections ORDER BY platform"
            )
            .fetchall()
        )
        return [dict(row) for row in rows]


def delete_connection(platform: str) -> None:
    """Forget one platform's connection record."""
    with _db_lock:
        conn = get_pool()
        conn.execute("DELETE FROM connections WHERE platform = ?", (platform,))
        conn.commit()
