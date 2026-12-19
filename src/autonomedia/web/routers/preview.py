"""Preview router: the exact draft the composer will receive, no publishing."""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from autonomedia.content.drafts import ensure_draft
from autonomedia.core.database import async_get_idea
from autonomedia.core.status import FAILED
from autonomedia.core.targets import idea_targets

logger = logging.getLogger("api_preview")

router = APIRouter(prefix="/ideas", tags=["preview"])

PREVIEW_FAILED_DETAIL = "Draft generation failed; see the runtime log for details."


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
        target_platforms = idea_targets(idea.get("platforms"))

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

        except Exception:
            # The gateway's message can carry URLs and internals; the log has
            # it, the page gets a generic line (audit v2.0 C3).
            logger.exception("Error rendering idea %s for %s", idea_id, platform)
            results[platform] = {"status": FAILED, "error": PREVIEW_FAILED_DETAIL}

    return {
        "idea_id": idea_id,
        "persisted": True,
        "results": results,
    }
