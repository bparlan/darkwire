"""Images (``media`` rows, M32S1): stored files, alt text, the idea's image."""

from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.database.ideas import _sync_idea_status
from autonomedia.core.events import insert as _event
from autonomedia.core.origin import ORIGINS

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


def set_media_alt(
    media_id: str, alt_text: str, origin: str, *, drafted_by_ai: bool = False
) -> dict[str, Any] | None:
    """Save an image's alt text; approved drafts keep the text they copied.

    ``origin`` is who saved it (one of ``core.origin.ORIGINS``); an AI draft
    the operator kept is saved as the operator's, with ``drafted_by_ai`` on
    the event (audit C5). Raises ``ValueError`` for an unknown origin.
    """
    if origin not in ORIGINS:
        raise ValueError(f"unknown alt-text origin {origin!r}")
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE media SET alt_text = ?, alt_origin = ? WHERE id = ?",
            (alt_text, origin, media_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return None
        _event(
            conn,
            "media.alt_set",
            media_id=media_id,
            origin=origin,
            drafted_by_ai=drafted_by_ai,
        )
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM media WHERE id = ?", (media_id,)
        ).fetchone()
        conn.commit()
    return dict(row)


# A draft still carrying an image counts while approved: a published one may
# repeat (recurring ideas), so it is listed too.
_APPROVED_WITH_MEDIA = """
    SELECT id, platform, spec_id, approved_at, media_alt FROM contents
    WHERE idea_id = ? AND media_id = ? AND approved_at IS NOT NULL
      AND rejected_at IS NULL
    ORDER BY platform, CAST(SUBSTR(spec_id, 2) AS INTEGER)
"""


def approved_drafts_with_media(idea_id: str, media_id: str) -> list[dict[str, Any]]:
    """The idea's approved drafts that would still post ``media_id`` (audit A5)."""
    with _db_lock:
        rows = get_pool().execute(_APPROVED_WITH_MEDIA, (idea_id, media_id)).fetchall()
    return [dict(row) for row in rows]


def unapprove_media_drafts(
    content_ids: list[str], media_id: str
) -> list[dict[str, Any]]:
    """Take approval from drafts that carry ``media_id``; returns those changed.

    A draft that no longer carries that image, or is not approved, is left
    alone: the operator unapproves exactly what the detach or swap listed.
    """
    changed: list[dict[str, Any]] = []
    with _db_lock:
        conn = get_pool()
        for content_id in dict.fromkeys(content_ids):
            row = conn.execute(
                "SELECT id, idea_id, platform, spec_id FROM contents "
                "WHERE id = ? AND media_id = ? AND approved_at IS NOT NULL",
                (content_id, media_id),
            ).fetchone()
            if row is None:
                continue
            conn.execute(
                "UPDATE contents SET approved_at = NULL, paused_at = NULL, "
                "auto_approved_at = NULL, veto_until = NULL WHERE id = ?",
                (content_id,),
            )
            _event(
                conn,
                "content.unapproved",
                platform=row["platform"],
                idea_id=row["idea_id"],
                content_id=content_id,
                media_id=media_id,
            )
            changed.append(dict(row))
        for idea_id in {item["idea_id"] for item in changed}:
            _sync_idea_status(conn, idea_id)
        conn.commit()
    return changed


def idea_draft_images(idea_id: str) -> list[dict[str, Any]]:
    """Each of the idea's drafts that carries an image: its own image and alt.

    ``media_alt`` is the alt text copied at approval (``NULL`` before), so
    this is the image and alt text that draft would post (audit A5).
    """
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                "SELECT id AS content_id, platform, spec_id, media_id, media_alt, "
                "approved_at FROM contents WHERE idea_id = ? AND media_id IS NOT NULL "
                "ORDER BY platform, CAST(SUBSTR(spec_id, 2) AS INTEGER)",
                (idea_id,),
            )
            .fetchall()
        )
    return [dict(row) for row in rows]


_UNREFERENCED = """
    SELECT id, path FROM media m
    WHERE created_at < ?
      AND NOT EXISTS (SELECT 1 FROM ideas i WHERE i.media_id = m.id)
      AND NOT EXISTS (SELECT 1 FROM contents c WHERE c.media_id = m.id)
"""


def unreferenced_media(created_before: str) -> list[dict[str, Any]]:
    """``media`` rows (id, path) older than ``created_before`` that nothing uses.

    ``created_before`` is a UTC ``YYYY-MM-DD HH:MM:SS`` stamp, the format of
    ``CURRENT_TIMESTAMP``.
    """
    with _db_lock:
        rows = get_pool().execute(_UNREFERENCED, (created_before,)).fetchall()
    return [dict(row) for row in rows]


def delete_unreferenced_media(
    media_ids: list[str], created_before: str
) -> list[dict[str, Any]]:
    """Delete those of ``media_ids`` still unreferenced; returns the rows deleted.

    The check runs again under the lock, so an image attached meanwhile stays.
    """
    deleted: list[dict[str, Any]] = []
    wanted = set(media_ids)
    with _db_lock:
        conn = get_pool()
        for row in conn.execute(_UNREFERENCED, (created_before,)).fetchall():
            if row["id"] not in wanted:
                continue
            conn.execute("DELETE FROM media WHERE id = ?", (row["id"],))
            deleted.append(dict(row))
        conn.commit()
    return deleted


def media_paths() -> set[str]:
    """The stored path of every ``media`` row."""
    with _db_lock:
        rows = get_pool().execute("SELECT path FROM media").fetchall()
    return {str(row["path"]) for row in rows}
