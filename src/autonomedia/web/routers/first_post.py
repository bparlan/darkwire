"""``/api/first-post``: the supervised first post per platform (P2.4)."""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autonomedia.core import first_post
from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.web.validation import REASON_MAX_CHARS, require_platform

router = APIRouter(prefix="/first-post", tags=["first-post"])


class UnconfirmRequest(BaseModel):
    """Request body for withdrawing a first-post confirmation: an optional reason."""

    reason: str = Field(default="", max_length=REASON_MAX_CHARS)


@router.get("")
def list_checklists() -> list[dict[str, Any]]:
    """Every platform's checklist, in the plan's order."""
    return first_post.all_checklists()


@router.get("/{platform}")
def get_checklist(platform: str) -> dict[str, Any]:
    """Return one platform's first-post checklist.

    Raises:
        HTTPException: 404 when the platform is not connectable.
    """
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS)
    return first_post.checklist(platform)


@router.post("/{platform}/confirm")
def confirm_first_post(platform: str) -> dict[str, Any]:
    """The operator looked at the published post: allow automatic publishing."""
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS)
    try:
        first_post.confirm(platform)
    except first_post.NotReady as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return first_post.checklist(platform)


@router.post("/{platform}/unconfirm")
def unconfirm_first_post(
    platform: str, payload: UnconfirmRequest | None = None
) -> dict[str, Any]:
    """Withdraw the confirmation: the platform goes back to manual posts only."""
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS)
    first_post.unconfirm(platform, reason=(payload or UnconfirmRequest()).reason)
    return first_post.checklist(platform)
