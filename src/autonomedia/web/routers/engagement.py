"""Engagement numbers and the replies inbox, read through the official APIs.

Reading happens in the ``engagement`` job; these endpoints only show what was
read, queue a fresh read, mark inbox items read and hide senders. Nothing is
posted.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from autonomedia import results, worker
from autonomedia.engagement import collect, store

router = APIRouter()


@router.get("/engagement")
def get_engagement(
    days: int = Query(14, ge=1, le=365), platform: str | None = None
) -> dict[str, Any]:
    """Published posts with their latest numbers, totals and the last reads."""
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
    queued = collect.queue_now()
    worker.wake()
    return {"queued": queued, "worker": worker.running()}


@router.get("/results")
def get_results(days: int = Query(30, ge=1, le=365)) -> dict[str, Any]:
    """What worked: the best posts, then reactions per platform and per idea."""
    return results.collect(days)


@router.get("/inbox")
def get_inbox(
    unread: bool = False,
    platform: str | None = None,
    show: store.Show = "all",
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    """Return inbox items (replies and mentions read back), newest first.

    The response carries ``items``, the ``unread`` count of new items across
    every platform, ``counts`` (new per filter on the chosen platform),
    ``hidden`` senders and ``sources`` (the last read per platform).
    ``unread=true`` lists only new items.
    """
    filters: tuple[store.Show, ...] = ("all", "replies", "mentions")
    return {
        "items": store.inbox(
            unread_only=unread, platform=platform, show=show, limit=limit
        ),
        "unread": store.unread_count(),
        "counts": {name: store.unread_count(platform, name) for name in filters},
        "new_days": store.NEW_DAYS,
        "hidden": store.hidden_senders(),
        "sources": collect.status(),
    }


class MarkRead(BaseModel):
    """Request body for marking inbox items read (or unread again)."""

    ids: list[int] | None = None  # omitted: every unread item the filters show
    unread: bool = False  # true: mark these unread again
    platform: str | None = None
    show: store.Show = "all"


@router.post("/inbox/read")
def mark_read(body: MarkRead) -> dict[str, Any]:
    """Mark the given inbox items read, or all the filters show without ``ids``.

    With ``unread=true`` the given items are marked unread again. Returns the
    ``ids`` that ``changed`` and how many new items are left (``unread``).
    """
    ids = store.mark_read(
        body.ids, unread=body.unread, platform=body.platform, show=body.show
    )
    return {"changed": len(ids), "ids": ids, "unread": store.unread_count()}


class Sender(BaseModel):
    """Request body for hiding an inbox sender, or showing them again."""

    platform: str
    author: str
    hidden: bool = True


@router.post("/inbox/senders")
def hide_sender(body: Sender) -> dict[str, Any]:
    """Hide everything from one sender on one platform, or show it again."""
    try:
        changed = store.hide_sender(body.platform, body.author, hidden=body.hidden)
    except store.UnnamedSender as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if changed is None:
        raise HTTPException(status_code=404, detail="Nobody of that name wrote")
    return {"changed": changed, "unread": store.unread_count()}
