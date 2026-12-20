"""The review queue (P4.3): list drafts with checks, reject, approve passing.

M31S1 adds each draft's scope and band, and "approve all passing" for a
Trusted scope.
"""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.core.database import ContentNotRejectable, get_idea, reject_content
from autonomedia.lifecycle import with_states
from autonomedia.progress import confidence, delegation
from autonomedia.review import approve_passing, queue

router = APIRouter()


@router.get("/review")
def get_review(idea_id: str | None = None) -> dict[str, Any]:
    """Drafts awaiting review with their checks; plain ``def``, off the loop."""
    items = queue(idea_id)
    return {
        "count": len(items),
        "items": items,
        "trusted_scopes": confidence.trusted_scopes(items),
        "auto_approved": delegation.waiting(),
    }


@router.post("/contents/{content_id}/reject")
def reject(content_id: str) -> dict[str, Any]:
    """Reject one draft: kept, never posted, and replaced by the reserve."""
    try:
        row = reject_content(content_id)
    except ContentNotRejectable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown content: {content_id}")
    return with_states([row])[0]


@router.post("/ideas/{idea_id}/approve-passing")
def approve_all_passing(idea_id: str) -> dict[str, Any]:
    """Approve every queued draft of the idea whose checks all pass."""
    if get_idea(idea_id) is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    return approve_passing(idea_id)


class Scope(BaseModel):
    """One confidence scope: who asked for the drafts, the platform, the kind."""

    origin: str = Field(max_length=20)
    platform: str = Field(max_length=40)
    kind: str = Field(max_length=20)


#: HTTP status per action error code.
HTTP_STATUS = {"invalid": 422, "not_found": 404, "refused": 403, "conflict": 409}


@router.post("/review/scopes/approve-passing")
def approve_scope_passing(scope: Scope) -> Any:
    """Approve every passing draft of one Trusted scope (M31S1); operator only."""
    try:
        return actions.run(
            "review.approve_scope", scope.model_dump(), origin="operator"
        )
    except ActionError as exc:
        raise HTTPException(HTTP_STATUS[exc.code], detail=exc.as_dict()) from None


class Delegate(BaseModel):
    """Turn auto-approve on or off for one scope (``origin|platform|kind``)."""

    scope: str = Field(max_length=100)
    on: bool


@router.get("/confidence")
def get_confidence() -> Any:
    """Trusted and delegated scopes, their offers, and drafts in veto (M31S2)."""
    return actions.run("confidence.show", {}, origin="operator")


@router.post("/confidence/delegate")
def delegate(body: Delegate) -> Any:
    """Turn auto-approve on (only when offered) or off; operator only."""
    try:
        return actions.run("confidence.delegate", body.model_dump(), origin="operator")
    except ActionError as exc:
        raise HTTPException(HTTP_STATUS[exc.code], detail=exc.as_dict()) from None
