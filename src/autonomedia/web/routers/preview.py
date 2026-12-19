"""Preview router: the exact draft the composer will receive, no publishing."""

import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from autonomedia.content.drafts import ensure_draft
from autonomedia.core.database import async_get_idea
from autonomedia.core.status import FAILED

logger = logging.getLogger("api_preview")

router = APIRouter(prefix="/ideas", tags=["preview"])


class PreviewRequest(BaseModel):
    """Request body naming platforms to preview; omitted: the idea's targets."""

    platforms: list[str] | None = None


@router.post("/{idea_id}/preview")
async def preview_rewrites(
    idea_id: str, payload: PreviewRequest | None = None
) -> dict[str, Any]:
    """Return per-platform rewrite previews for one idea; never publishes."""
    idea = await async_get_idea(idea_id)
    if not idea:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Idea {idea_id} not found",
        )

    # Determine target platforms
    target_platforms = payload.platforms if payload and payload.platforms else []
    if not target_platforms:
        raw_platforms = idea.get("platforms", "[]")
        if isinstance(raw_platforms, str):
            try:
                target_platforms = json.loads(raw_platforms)
            except Exception:
                target_platforms = []
        elif isinstance(raw_platforms, list):
            target_platforms = raw_platforms

    if not target_platforms:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Add a target platform before generating drafts",
        )

    results = {}
    for platform in target_platforms:
        platform = platform.lower()
        logger.info("API rendering draft for idea %s to %s", idea_id, platform)
        try:
            # The draft the scheduler types, so preview cannot drift from compose.
            draft = await ensure_draft(idea, platform)
            results[platform] = {
                "rewrite": draft["body"],
                "provider": draft["provider"],
                "model": draft["model"],
            }

        except Exception as e:
            err_msg = str(e)
            logger.exception("Error rendering idea %s for %s: %s", idea_id, platform, e)
            results[platform] = {"status": FAILED, "error": err_msg}

    return {
        "idea_id": idea_id,
        "persisted": True,
        "results": results,
    }
