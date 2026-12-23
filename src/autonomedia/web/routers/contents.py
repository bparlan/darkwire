"""Contents router: reviewable per-platform drafts."""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from openai import OpenAIError
from pydantic import BaseModel, Field

from autonomedia import calendar
from autonomedia.ai.freellmapi import RewriteError
from autonomedia.content.drafts import rerender_draft
from autonomedia.content.render import decorate_draft
from autonomedia.core.config import PLATFORMS
from autonomedia.core.content_state import STATES
from autonomedia.core.database import (
    ImageNeedsAltText,
    NotSchedulable,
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
from autonomedia.review_steps import restore_text
from autonomedia.web.validation import DRAFT_BODY_MAX_CHARS, require_platform

logger = logging.getLogger("autonomedia.contents")

router = APIRouter(prefix="/contents", tags=["contents"])


class ContentEdit(BaseModel):
    """``replaces`` names the variant being edited; empty means the newest."""

    body: str = Field(max_length=DRAFT_BODY_MAX_CHARS)
    replaces: str | None = None


class Rerender(BaseModel):
    """``replaces`` names the variant to redraft; ``fresh`` asks for new wording."""

    replaces: str | None = None
    fresh: bool = False


class SetTime(BaseModel):
    """``at``: a local or offset time, empty for none; ``undo`` puts one back."""

    at: str | None = Field(default=None, max_length=40)
    undo: bool = False


class Restore(BaseModel):
    """``replaces``: the draft that the earlier text takes the place of."""

    replaces: str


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
    """Return drafts for one idea, or a filtered view for the All drafts page.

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
async def rerender_content(
    idea_id: str, platform: str, payload: Rerender | None = None
) -> dict[str, Any]:
    """Re-resolve handles, rewrite and render, then append a new spec row.

    When no usable text comes back the stored draft stays, and the answer is
    502 (the model) or 422 (the text cannot be posted as it is).
    """
    require_platform(platform, allowed=PLATFORMS)
    idea = await async_get_idea(idea_id)
    if idea is None:
        raise HTTPException(status_code=404, detail=f"unknown idea: {idea_id}")
    options = payload or Rerender()
    avoid: list[str] | None = None
    if options.replaces is not None:
        old = await async_get_content(options.replaces)
        if old is None or (old["idea_id"], old["platform"]) != (idea_id, platform):
            raise HTTPException(
                status_code=422,
                detail=f"{options.replaces} is not a draft of {idea_id} on {platform}",
            )
        avoid = [old["body"]] if options.fresh else None
    try:
        return await rerender_draft(
            idea, platform, replaces=options.replaces, avoid=avoid
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (RewriteError, OpenAIError) as exc:
        # The exception may quote the gateway's reply: it goes to the log only.
        logger.warning("no new %s draft for %s: %s", platform, idea_id, exc)
        raise HTTPException(
            status_code=502,
            detail="the model gave no usable text; the draft is unchanged",
        ) from exc


async def _stated(content_id: str) -> dict[str, Any]:
    """The content row after an action, with its one state."""
    row = await async_get_content(content_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown content: {content_id}")
    return (await asyncio.to_thread(with_states, [row]))[0]


@router.post("/{content_id}/restore", status_code=201)
def restore_content(content_id: str, payload: Restore) -> dict[str, Any]:
    """Undo an edit or a new version: the earlier text becomes the newest again."""
    try:
        row = restore_text(content_id, payload.replaces)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown content: {content_id}")
    return decorate_draft(row)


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


@router.post("/{content_id}/time")
def set_time(content_id: str, payload: SetTime) -> dict[str, Any]:
    """Post this approved draft at a set time, or by its rhythm again (M40S1)."""
    try:
        if payload.undo:
            result = calendar.restore_time(content_id, payload.at)
        else:
            result = calendar.set_time(content_id, payload.at)
    except calendar.BadTime as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except NotSchedulable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail=f"unknown content: {content_id}")
    return result
