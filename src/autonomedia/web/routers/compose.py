"""Composer-check router: type one draft into the real post box, never submit.

This is the observable half of the compose contract. The operator picks a
platform, the exact stored draft is typed into that platform's composer, read
back and screenshotted, and the screenshot is served here so the rail can show
it beside the draft it came from. Nothing is submitted: the publish path stays
in ``publish.py`` and is the only code allowed to click Publish.
"""

import asyncio
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from autonomedia.core import sessions
from autonomedia.core.config import PLATFORMS, project_path
from autonomedia.core.database import (
    async_get_content,
    async_get_idea,
    async_init_db,
    async_latest_compose_attempt,
)
from autonomedia.core.platform.base import EVIDENCE_DIR
from autonomedia.scheduler import compose_platform
from autonomedia.web.validation import require_platform

logger = logging.getLogger("api_compose")

router = APIRouter(prefix="/ideas", tags=["compose"])


class ComposeRequest(BaseModel):
    """Request body naming the platform whose composer gets the draft."""

    platform: str


def _require_platform(platform: str) -> str:
    name = platform.strip().lower()
    require_platform(name, allowed=PLATFORMS, detail=f"unknown platform: {platform}")
    return name


async def _compose_state(idea_id: str, platform: str) -> dict[str, Any]:
    """Assemble the attempt plus the draft it was typed from."""
    attempt = await async_latest_compose_attempt(idea_id, platform)
    if attempt is None:
        return {
            "idea_id": idea_id,
            "platform": platform,
            "dry_run": True,
            "submitted": False,
            "composed": False,
            "draft": None,
            "attempt": None,
            "evidence_url": None,
        }
    draft = (
        await async_get_content(attempt["content_id"])
        if attempt.get("content_id")
        else None
    )
    observed = attempt.get("observed_text")
    matches = (
        None
        if observed is None or draft is None
        else " ".join(observed.split()) == " ".join(draft["body"].split())
    )
    evidence_url = (
        f"/api/ideas/{idea_id}/compose/{platform}/evidence.png"
        if attempt.get("evidence_path")
        else None
    )
    return {
        "idea_id": idea_id,
        "platform": platform,
        "dry_run": True,
        "submitted": False,
        "composed": attempt.get("status") == "composed",
        "draft": (
            None
            if draft is None
            else {"spec_id": draft["spec_id"], "body": draft["body"]}
        ),
        "attempt": {
            "id": attempt["id"],
            "status": attempt["status"],
            "error": attempt.get("error_log"),
            "observed_text": observed,
            "evidence_path": attempt.get("evidence_path"),
            "text_matches": matches,
            "created_at": attempt.get("created_at"),
        },
        "evidence_url": evidence_url,
    }


@router.get("/{idea_id}/compose/{platform}")
async def compose_state(idea_id: str, platform: str) -> dict[str, Any]:
    """Return the latest compose attempt for an idea and platform."""
    name = _require_platform(platform)
    if await async_get_idea(idea_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown idea: {idea_id}"
        )
    return await _compose_state(idea_id, name)


@router.post("/{idea_id}/compose")
async def compose_idea(idea_id: str, payload: ComposeRequest) -> dict[str, Any]:
    """Type the idea's stored draft into one composer; never submit."""
    await async_init_db()
    platform = _require_platform(payload.platform)
    idea = await async_get_idea(idea_id)
    if idea is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown idea: {idea_id}"
        )

    from autonomedia import apis

    if apis.uses_api(platform):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"{platform} posts through its official API: there is no composer "
                "to check. Publish the approved draft instead."
            ),
        )
    state = await asyncio.to_thread(sessions.session_state, platform)
    if not sessions.usable(state):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"{platform} session is {state['status']} ({state['reason']}); "
                f"run `autonomedia connect {platform}` first"
            ),
        )

    logger.info("Composer check for idea %s on %s (no submit)", idea_id, platform)
    composed = await compose_platform(idea, platform, require_verified=False)
    state = await _compose_state(idea_id, platform)
    if state["attempt"] is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"{platform} composer did not record an attempt; check the server log"
            ),
        )
    state["composed"] = composed and state["attempt"]["status"] == "composed"
    return state


@router.get("/{idea_id}/compose/{platform}/evidence.png")
async def compose_evidence(idea_id: str, platform: str) -> FileResponse:
    """Serve the latest attempt's screenshot, confined to the evidence dir."""
    name = _require_platform(platform)
    attempt = await async_latest_compose_attempt(idea_id, name)
    stored = attempt.get("evidence_path") if attempt else None
    if not stored:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="no evidence screenshot for the latest compose attempt",
        )
    # Older rows store paths relative to the project; newer ones are absolute.
    path = project_path(stored).resolve()  # noqa: ASYNC240 - local stat
    evidence_root = Path(EVIDENCE_DIR).resolve()  # noqa: ASYNC240 - local stat
    if evidence_root not in path.parents or not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="evidence file not readable"
        )
    return FileResponse(path, media_type="image/png")
