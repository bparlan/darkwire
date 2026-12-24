"""Shared texts (M36S2): one wording for several platforms' drafts."""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autonomedia.content import texts
from autonomedia.core.database import async_get_idea, latest_contents_for_ideas
from autonomedia.web.validation import DRAFT_BODY_MAX_CHARS

logger = logging.getLogger("autonomedia.texts")

router = APIRouter(prefix="/texts", tags=["texts"])


#: What the operator wants changed in a text, at most.
WISH_MAX_CHARS = 500


class WriteTexts(BaseModel):
    """Which drafts new texts replace: by id, or the newest of ``platforms``.

    ``fill`` also gives the text to target platforms without any draft; ``wish``
    is what to change in the current text.
    """

    idea_id: str = Field(max_length=100)
    content_ids: list[str] = Field(default_factory=list, max_length=50)
    platforms: list[str] = Field(default_factory=list, max_length=20)
    fresh: bool = False
    fill: bool = False
    wish: str = Field(default="", max_length=WISH_MAX_CHARS)


class EditText(BaseModel):
    """The operator's wording for the given drafts."""

    idea_id: str = Field(max_length=100)
    content_ids: list[str] = Field(min_length=1, max_length=50)
    body: str = Field(max_length=DRAFT_BODY_MAX_CHARS)


async def _idea(idea_id: str) -> dict[str, Any]:
    idea = await async_get_idea(idea_id)
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    return idea


def _rows(body: WriteTexts) -> list[dict[str, Any]]:
    if body.content_ids:
        return texts.rows_of(body.idea_id, body.content_ids)
    latest = latest_contents_for_ideas([body.idea_id]).get(body.idea_id, [])
    return [row for row in latest if row["platform"] in body.platforms]


def _answer(result: dict[str, Any]) -> dict[str, Any]:
    """The result with plain reasons; a gateway's own words go to the log only."""
    failed = []
    for row in result["failed"]:
        error = row["error"]
        logger.warning("no new text for %s: %s", ", ".join(row["platforms"]), error)
        plain = isinstance(error, ValueError)
        failed.append(
            {
                "platforms": row["platforms"],
                "error": str(error) if plain else "the model gave no usable text",
            }
        )
    return {"changed": result["changed"], "failed": failed}


@router.post("/write")
async def write(body: WriteTexts) -> dict[str, Any]:
    """Write one new text per size in place of the drafts; nothing is approved.

    A draft whose text could not be written stays as it is, under ``failed``.
    """
    idea = await _idea(body.idea_id)
    try:
        rows = await asyncio.to_thread(_rows, body)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not rows:
        raise HTTPException(status_code=422, detail="no drafts to write a text for")
    return _answer(
        await texts.write_texts(
            idea, rows, fresh=body.fresh, fill=body.fill, wish=body.wish.strip()
        )
    )


@router.put("")
async def edit(body: EditText) -> dict[str, Any]:
    """Store the operator's wording for these drafts; each keeps its own handles."""
    if not body.body.strip():
        raise HTTPException(status_code=422, detail="the text must not be empty")
    idea = await _idea(body.idea_id)
    try:
        rows = await asyncio.to_thread(texts.rows_of, body.idea_id, body.content_ids)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if len({texts.size_of(row["platform"]) for row in rows}) > 1:
        raise HTTPException(
            status_code=422, detail="one text cannot be both the short and the long one"
        )
    try:
        result = await asyncio.to_thread(texts.edit_text, idea, rows, body.body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _answer(result)
