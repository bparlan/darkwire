"""Contents router: reviewable per-platform drafts."""

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autonomedia.content.drafts import rerender_draft
from autonomedia.content.render import decorate_draft
from autonomedia.core.config import PLATFORMS
from autonomedia.core.content_state import STATES
from autonomedia.core.database import (
    ImageNeedsAltText,
    async_approve_content,
    async_get_content,
    async_get_content_variants,
    async_get_contents,
    async_get_idea,
    async_list_contents,
    async_pause_content,
    async_resume_content,
    async_save_content,
)
from autonomedia.lifecycle import filter_state, with_states
from autonomedia.web.validation import DRAFT_BODY_MAX_CHARS, require_platform

router = APIRouter(prefix="/contents", tags=["contents"])


class ContentEdit(BaseModel):
    """``replaces`` names the variant being edited; empty means the newest."""

    body: str = Field(max_length=DRAFT_BODY_MAX_CHARS)
    replaces: str | None = None


@router.get("")
async def list_contents(
    idea_id: str | None = None,
    latest_only: bool = False,
    q: str | None = None,
    platform: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return drafts for one idea, or a filtered view for the Contents page.

    Every row carries its one ``state`` (plan D1); ``status`` filters on it,
    so with a filter the page is cut after the states are known.
    """
    if status is not None and status not in STATES:
        raise HTTPException(
            status_code=422,
            detail=f"unknown state {status!r}; expected one of {', '.join(STATES)}",
        )
    if idea_id:
        rows = await async_get_contents(idea_id)
    else:
        rows = await async_list_contents(
            latest_only=latest_only,
            q=q,
            platform=platform,
            limit=None if status else limit,
            offset=0 if status else offset,
        )
    stated = filter_state(await asyncio.to_thread(with_states, rows), status)
    if status and not idea_id:
        stated = stated[max(0, offset) : max(0, offset) + max(0, min(limit, 500))]
    return [decorate_draft(row) for row in stated]


@router.put("/{idea_id}/{platform}")
async def edit_content(
    idea_id: str, platform: str, payload: ContentEdit
) -> dict[str, Any]:
    """Store an operator edit as a new draft row with the next spec id.

    It continues the edited variant's line (``replaces``, default the pair's
    newest live draft) and revokes only that line's approval.
    """
    body = payload.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="body must not be empty")
    require_platform(platform, allowed=PLATFORMS)
    if await async_get_idea(idea_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown idea: {idea_id}")
    try:
        row = await async_save_content(
            idea_id,
            platform,
            body,
            provider="operator",
            model="operator",
            replaces=payload.replaces,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return decorate_draft(row)


@router.get("/{idea_id}/{platform}/variants")
async def list_variants(idea_id: str, platform: str) -> list[dict[str, Any]]:
    """Every stored spec for one idea and platform, newest first."""
    require_platform(platform, allowed=PLATFORMS)
    return [
        decorate_draft(row)
        for row in await async_get_content_variants(idea_id, platform)
    ]


@router.post("/{idea_id}/{platform}/rerender", status_code=201)
async def rerender_content(idea_id: str, platform: str) -> dict[str, Any]:
    """Re-resolve handles, rewrite and render, then append a new spec row."""
    require_platform(platform, allowed=PLATFORMS)
    idea = await async_get_idea(idea_id)
    if idea is None:
        raise HTTPException(status_code=404, detail=f"unknown idea: {idea_id}")
    return await rerender_draft(idea, platform)


async def _stated(content_id: str) -> dict[str, Any]:
    """The content row after an action, with its one state."""
    row = await async_get_content(content_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown content: {content_id}")
    return (await asyncio.to_thread(with_states, [row]))[0]


@router.post("/{content_id}/approve")
async def approve_content(content_id: str) -> dict[str, Any]:
    """Approve exactly this draft row; later text does not inherit it."""
    try:
        row = await async_approve_content(content_id)
    except ImageNeedsAltText as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown content: {content_id}")
    return await _stated(content_id)


@router.post("/{content_id}/pause")
async def pause_content(content_id: str) -> dict[str, Any]:
    """Pause an approved draft without revoking its approval."""
    try:
        row = await async_pause_content(content_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown content: {content_id}")
    return await _stated(content_id)


@router.post("/{content_id}/resume")
async def resume_content(content_id: str) -> dict[str, Any]:
    """Resume a paused draft; returns 409 when it was never approved."""
    try:
        row = await async_resume_content(content_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown content: {content_id}")
    return await _stated(content_id)
