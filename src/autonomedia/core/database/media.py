"""Images (``media`` rows, M32S1): stored files, alt text, the idea's image."""

from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.events import insert as _event

SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    path TEXT NOT NULL,
    mime TEXT NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    bytes INTEGER NOT NULL,
    alt_text TEXT NOT NULL DEFAULT '',
    alt_origin TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

_COLUMNS = (
    "id, sha256, path, mime, width, height, bytes, alt_text, alt_origin, created_at"
)


def store_media(
    media_id: str,
    sha256: str,
    path: str,
    mime: str,
    width: int,
    height: int,
    size: int,
) -> dict[str, Any]:
    """Insert one stored image, or return the row that already has its bytes."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "INSERT INTO media (id, sha256, path, mime, width, height, bytes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(sha256) DO NOTHING",
            (media_id, sha256, path, mime, width, height, size),
        )
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM media WHERE sha256 = ?", (sha256,)
        ).fetchone()
        conn.commit()
    return dict(row)


def get_media(media_id: str) -> dict[str, Any] | None:
    """One stored image, or ``None``."""
    with _db_lock:
        row = (
            get_pool()
            .execute(f"SELECT {_COLUMNS} FROM media WHERE id = ?", (media_id,))
            .fetchone()
        )
    return dict(row) if row else None


def set_idea_media(idea_id: str, media_id: str | None) -> bool:
    """Attach an image to an idea (``None`` detaches); ``False`` when unknown.

    Forward-looking like an edit: drafts already written keep what they carry.
    """
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE ideas SET media_id = ? WHERE id = ?", (media_id, idea_id)
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return False
        if media_id is None:
            _event(conn, "media.detached", idea_id=idea_id)
        else:
            _event(conn, "media.attached", idea_id=idea_id, media_id=media_id)
        conn.commit()
    return True


def set_media_alt(media_id: str, alt_text: str, origin: str) -> dict[str, Any] | None:
    """Save an image's alt text; approved drafts keep the text they copied."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE media SET alt_text = ?, alt_origin = ? WHERE id = ?",
            (alt_text, origin, media_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return None
        _event(conn, "media.alt_set", media_id=media_id, origin=origin)
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM media WHERE id = ?", (media_id,)
        ).fetchone()
        conn.commit()
    return dict(row)
