"""The time the operator set for an approved draft: ``contents.pinned_at`` (M40)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.events import insert as _event


class NotSchedulable(ValueError):
    """The draft cannot have a time: not approved, posted already, or replaced."""


def set_pinned_at(content_id: str, at: datetime | None) -> dict[str, Any] | None:
    """Give an approved draft its time, or take it away with ``None``.

    Returns:
        ``content_id``, ``pinned_at`` and ``before`` (for undo), or ``None``
        when there is no such draft.

    Raises:
        NotSchedulable: a time for a draft that would never post.
    """
    with _db_lock:
        conn = get_pool()
        row = conn.execute(
            "SELECT idea_id, platform, approved_at, rejected_at, pinned_at, "
            "EXISTS (SELECT 1 FROM post_history p WHERE p.content_id = contents.id "
            "AND p.status = 'published') AS posted, "
            "EXISTS (SELECT 1 FROM contents x WHERE x.replaces = contents.id) "
            "AS replaced FROM contents WHERE id = ?",
            (content_id,),
        ).fetchone()
        if row is None:
            return None
        if at is not None:
            if row["posted"]:
                raise NotSchedulable("this text has already been posted")
            if row["replaced"]:
                raise NotSchedulable("a newer version took this text's place")
            if row["approved_at"] is None or row["rejected_at"] is not None:
                raise NotSchedulable("only an approved text can have a time")
        stored = at.astimezone(UTC).isoformat() if at else None
        if stored != row["pinned_at"]:
            conn.execute(
                "UPDATE contents SET pinned_at = ? WHERE id = ?", (stored, content_id)
            )
            _event(
                conn,
                "content.pinned" if stored else "content.unpinned",
                platform=row["platform"],
                idea_id=row["idea_id"],
                content_id=content_id,
                at=stored,
            )
        conn.commit()
    return {
        "content_id": content_id,
        "pinned_at": stored,
        "before": row["pinned_at"],
    }


__all__ = ["NotSchedulable", "set_pinned_at"]
