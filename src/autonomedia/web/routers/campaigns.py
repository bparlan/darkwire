"""``/api/campaigns``: ideas on one topic that take turns (M38).

Plain ``def`` routes: SQLite work runs in FastAPI's threadpool.
"""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autonomedia.campaigns import hide_offer, overview
from autonomedia.campaigns import leave as leave_campaign
from autonomedia.core.database import (
    CAMPAIGN_NAME_MAX_CHARS,
    UnknownIdea,
    join_campaign,
    restore_campaigns,
)

router = APIRouter(prefix="/campaigns", tags=["campaigns"])

IdeaId = Annotated[str, Field(max_length=100)]
IDEAS_LIMIT = 100


class Join(BaseModel):
    """The ideas that become one campaign."""

    idea_ids: list[IdeaId] = Field(min_length=2, max_length=IDEAS_LIMIT)
    name: str | None = Field(default=None, max_length=CAMPAIGN_NAME_MAX_CHARS)


class Leave(BaseModel):
    """The ideas that go back to being on their own."""

    idea_ids: list[IdeaId] = Field(min_length=1, max_length=IDEAS_LIMIT)


class Restore(BaseModel):
    """``before`` as a join or a leave answered it."""

    before: dict[IdeaId, str | None] = Field(min_length=1, max_length=IDEAS_LIMIT)


class Offer(BaseModel):
    """*Not now* for one topic, or its undo."""

    topic: str = Field(min_length=1, max_length=CAMPAIGN_NAME_MAX_CHARS)
    hidden: bool = True


def _run(change: Callable[[], Any]) -> Any:
    try:
        return change()
    except UnknownIdea as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("")
def read_campaigns() -> dict[str, Any]:
    """Every campaign with its ideas, and topics that could become one."""
    return overview()


@router.post("/join")
def join(payload: Join) -> Any:
    """Make one campaign of the ideas; drafts and history stay."""
    return _run(lambda: join_campaign(payload.idea_ids, payload.name))


@router.post("/leave")
def leave(payload: Leave) -> Any:
    """Take the ideas out of their campaign."""
    return _run(lambda: leave_campaign(payload.idea_ids))


@router.post("/restore")
def restore(payload: Restore) -> dict[str, bool]:
    """Undo a join or a leave."""
    _run(lambda: restore_campaigns(payload.before))
    return {"restored": True}


@router.post("/offers")
def answer_offer(payload: Offer) -> dict[str, bool]:
    """Hide the offer for a topic, or show it again."""
    hide_offer(payload.topic, payload.hidden)
    return {"hidden": payload.hidden}
