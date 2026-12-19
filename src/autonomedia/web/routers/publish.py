"""Publish router: the one endpoint that clicks Publish."""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from pydantic import BaseModel

from autonomedia.core.database import get_content, latest_publish_attempt
from autonomedia.publish import (
    PublishError,
    check_publish_ready,
    record_link,
    run_publish,
)

logger = logging.getLogger("api_publish")

router = APIRouter(prefix="/contents", tags=["publish"])


class PublishRequest(BaseModel):
    """A retry names the content and nothing else."""

    confirm: bool = False


@router.post("/{content_id}/publish", status_code=status.HTTP_202_ACCEPTED)
async def publish_content(
    content_id: str, background: BackgroundTasks
) -> dict[str, Any]:
    """Validate the gates and schedule one publish attempt for one content."""
    try:
        await asyncio.to_thread(check_publish_ready, content_id)
    except PublishError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    background.add_task(run_publish, content_id, "manual")
    logger.info(f"Publish scheduled for content {content_id}")
    return {
        "content_id": content_id,
        "status": "publishing",
        "attempt": "scheduled",
    }


@router.get("/{content_id}/publish")
def publish_status(content_id: str) -> dict[str, Any]:
    """The latest publish attempt, so the page can follow a background publish."""
    if get_content(content_id) is None:
        raise HTTPException(status_code=404, detail=f"content {content_id} not found")
    return {"content_id": content_id, "attempt": latest_publish_attempt(content_id)}


class LinkRequest(BaseModel):
    """The real address of the post, copied from the platform."""

    url: str


@router.post("/{content_id}/attempts/{attempt_id}/link")
def record_attempt_link(
    content_id: str, attempt_id: int, payload: LinkRequest
) -> dict[str, Any]:
    """Give a needs_review or published attempt its real post link.

    Clicks nothing: the operator found the post and copies its address here.
    """
    try:
        result = record_link(content_id, attempt_id, payload.url)
    except PublishError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    logger.info(f"Link recorded for attempt {attempt_id}: {result['url']}")
    return result


@router.post("/{content_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_content(
    content_id: str, payload: PublishRequest, background: BackgroundTasks
) -> dict[str, Any]:
    """Retry explicitly; the confirmation flag keeps a stray click inert."""
    if not payload.confirm:
        raise HTTPException(
            status_code=422,
            detail="retry requires confirm=true",
        )
    try:
        await asyncio.to_thread(check_publish_ready, content_id)
    except PublishError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    background.add_task(run_publish, content_id, "manual-retry")
    logger.info(f"Retry scheduled for content {content_id}")
    return {"content_id": content_id, "status": "publishing", "attempt": "retry"}
