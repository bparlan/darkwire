"""The review queue (P4.3): list drafts with checks, reject, approve passing.

M31S1 adds each draft's scope and band, and "approve all passing" for a
Trusted scope.
"""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.core.config import settings
from autonomedia.core.database import ContentNotRejectable, get_idea, reject_content
from autonomedia.lifecycle import with_states
from autonomedia.progress import confidence, delegation
from autonomedia.review import approve_passing, queue
from autonomedia.review_steps import restore_texts, steps

router = APIRouter()

#: HTTP status per action error code.
HTTP_STATUS = {"invalid": 422, "not_found": 404, "refused": 403, "conflict": 409}


def _run(name: str, params: dict[str, Any]) -> Any:
    """Run one action as the operator; its error becomes the HTTP status."""
    try:
        return actions.run(name, params, origin="operator")
    except ActionError as exc:
        raise HTTPException(HTTP_STATUS[exc.code], detail=exc.as_dict()) from None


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


@router.get("/review/ideas")
def get_steps(idea_id: str | None = None) -> dict[str, Any]:
    """The review as steps: one idea at a time, one draft per platform (M36S1)."""
    items = queue(idea_id)
    found = steps(idea_id, items=items)
    switched_on = settings.publishable_platforms
    return {
        "count": len(found),
        "platforms_off": sorted(
            {item["platform"] for item in items if item["platform"] not in switched_on}
        ),
        "texts": sum(len(step["drafts"]) for step in found),
        "ideas": found,
        "trusted_scopes": confidence.trusted_scopes(items),
    }


class Decision(BaseModel):
    """One step's outcome; ``anyway`` names failing drafts approved knowingly.

    ``keep`` names drafts whose platform keeps the text it posted last.
    """

    idea_id: str = Field(max_length=100)
    approve: list[str] = Field(default_factory=list, max_length=100)
    reject: list[str] = Field(default_factory=list, max_length=100)
    anyway: list[str] = Field(default_factory=list, max_length=100)
    keep: list[str] = Field(default_factory=list, max_length=100)


@router.post("/review/decide")
def decide_step(body: Decision) -> Any:
    """Approve and reject drafts of one idea; operator only."""
    return _run("review.decide", body.model_dump())


class Undo(BaseModel):
    """The drafts whose decision is taken back, and the old texts it kept."""

    content_ids: list[str] = Field(default_factory=list, max_length=200)
    kept: list[str] = Field(default_factory=list, max_length=200)


@router.post("/review/undo")
def undo_step(body: Undo) -> Any:
    """Put decided drafts back in review; one that is posting or posted stays."""
    return _run("review.undo", body.model_dump())


class Swap(BaseModel):
    """An earlier draft and the one that took its place."""

    old: str | None = Field(default=None, max_length=100)
    new: str = Field(max_length=100)


class Restore(BaseModel):
    """The changed drafts to bring back."""

    pairs: list[Swap] = Field(min_length=1, max_length=50)


@router.post("/review/restore")
def restore_step(body: Restore) -> dict[str, Any]:
    """Undo an edit or a new text: the earlier drafts become current again."""
    return restore_texts([(pair.old, pair.new) for pair in body.pairs])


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


@router.post("/review/scopes/approve-passing")
def approve_scope_passing(scope: Scope) -> Any:
    """Approve every passing draft of one Trusted scope (M31S1); operator only."""
    return _run("review.approve_scope", scope.model_dump())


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
    return _run("confidence.delegate", body.model_dump())
