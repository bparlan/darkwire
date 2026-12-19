"""Engagement numbers and the replies inbox, read through the official APIs.

Reading happens in the ``engagement`` job; these endpoints only show what was
read, queue a fresh read, and mark inbox items read. Nothing is posted.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from autonomedia import worker
from autonomedia.core.database import init_db
from autonomedia.engagement import collect, store

router = APIRouter()


@router.get("/engagement")
def get_engagement(
    days: int = Query(14, ge=1, le=365), platform: str | None = None
) -> dict[str, Any]:
    """Published posts with their latest numbers, totals and the last reads."""
    init_db()
    posts = store.posts_with_metrics(days, platform)
    return {
        "days": days,
        "posts": posts,
        "totals": store.totals(posts),
        "sources": collect.status(),
    }


@router.post("/engagement/refresh", status_code=202)
def refresh() -> dict[str, Any]:
    """Queue a read for every platform with API credentials, now."""
    init_db()
    queued = collect.queue_now()
    worker.wake()
    return {"queued": queued, "worker": worker.running()}


@router.get("/inbox")
def get_inbox(
    unread: bool = False,
    platform: str | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    """Return inbox items (replies and mentions read back), newest first.

    The response carries ``items``, the total ``unread`` count across every
    platform, and ``sources`` (the last read per platform). ``unread=true``
    lists only unread items; ``platform`` narrows to one platform.
    """
    init_db()
    return {
        "items": store.inbox(unread_only=unread, platform=platform, limit=limit),
        "unread": store.unread_count(),
        "sources": collect.status(),
    }


class MarkRead(BaseModel):
    """Request body for marking inbox items read (or unread again)."""

    ids: list[int] | None = None  # omitted: every unread item
    unread: bool = False  # true: mark these unread again


@router.post("/inbox/read")
def mark_read(body: MarkRead) -> dict[str, Any]:
    """Mark the given inbox items read, or every unread item when ``ids`` is omitted.

    With ``unread=true`` the given items are marked unread again. Returns how
    many rows ``changed`` and the remaining ``unread`` count.
    """
    init_db()
    changed = store.mark_read(body.ids, unread=body.unread)
    return {"changed": changed, "unread": store.unread_count()}
