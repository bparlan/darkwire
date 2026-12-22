"""Shared texts (``texts`` rows, schema v20): one wording for several platforms.

An idea has a short and a long text (M36S2). ``body`` keeps its brand tokens;
each platform's draft (``contents.text_id``) is that text with the platform's
own handles, tags and link. Rows are never changed: an edit is a new text.
"""

from __future__ import annotations

import uuid
from typing import Any

from autonomedia.core import origin as work_origin
from autonomedia.core.database.connection import _db_lock, get_pool

SHORT, LONG = "short", "long"


def create_text(
    idea_id: str,
    size: str,
    body: str,
    *,
    source: str,
    provider: str,
    model: str,
) -> dict[str, Any]:
    """Store one shared text; ``source`` is the idea's text it was written from."""
    text_id = str(uuid.uuid4())
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "INSERT INTO texts (id, idea_id, size, body, source, provider, model, "
            "origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                text_id,
                idea_id,
                size,
                body,
                source,
                provider,
                model,
                work_origin.current(),
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM texts WHERE id = ?", (text_id,)).fetchone()
    return dict(row)


def get_text(text_id: str) -> dict[str, Any] | None:
    """One shared text, or ``None``."""
    with _db_lock:
        row = (
            get_pool().execute("SELECT * FROM texts WHERE id = ?", (text_id,))
        ).fetchone()
    return dict(row) if row else None


def drop_unused_text(text_id: str) -> None:
    """Remove a text no draft was made from (every platform refused it)."""
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "DELETE FROM texts WHERE id = ? AND NOT EXISTS "
            "(SELECT 1 FROM contents c WHERE c.text_id = texts.id)",
            (text_id,),
        )
        conn.commit()


def current_text(idea_id: str, size: str, source: str) -> dict[str, Any] | None:
    """The idea's newest text of ``size`` still in use and written from ``source``.

    In use: at least one live draft of it is not rejected. A platform added
    later gets this text instead of a new one.
    """
    with _db_lock:
        row = (
            get_pool()
            .execute(
                "SELECT t.* FROM texts t WHERE t.idea_id = ? AND t.size = ? "
                "AND t.source = ? AND EXISTS (SELECT 1 FROM contents c "
                "WHERE c.text_id = t.id AND c.rejected_at IS NULL AND NOT EXISTS "
                "(SELECT 1 FROM contents x WHERE x.replaces = c.id)) "
                "ORDER BY t.rowid DESC LIMIT 1",
                (idea_id, size, source),
            )
            .fetchone()
        )
    return dict(row) if row else None


__all__ = [
    "LONG",
    "SHORT",
    "create_text",
    "current_text",
    "drop_unused_text",
    "get_text",
]
