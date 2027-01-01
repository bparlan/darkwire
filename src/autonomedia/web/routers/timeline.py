"""The Calendar (M40S1), its forecast (P5.4) and its history (M40S2)."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from autonomedia import calendar, history
from autonomedia.core.database import NotSchedulable
from autonomedia.core.timeutil import parse_utc
from autonomedia.forecast import DEFAULT_DAYS, MAX_DAYS
from autonomedia.timeline import future

router = APIRouter()
logger = logging.getLogger(__name__)

#: Posts two weeks can show at most; more is no page of ours.
SHOWN_MAX = 500

# The forecast subprocess's stderr is a traceback with paths; it goes to the
# log, never to the page (audit v2.0 C3).
FORECAST_FAILED_DETAIL = "The forecast failed; see the runtime log for details."


async def _forecast(days: int, *, fresh: bool) -> dict[str, Any]:
    try:
        return await future(days, fresh=fresh)
    except (RuntimeError, TimeoutError) as exc:
        logger.exception("forecast failed")
        raise HTTPException(status_code=500, detail=FORECAST_FAILED_DETAIL) from exc


@router.get("/forecast")
async def get_forecast(
    days: int = Query(DEFAULT_DAYS, ge=1, le=MAX_DAYS),
    fresh: bool = False,
) -> dict[str, Any]:
    """What the scheduler would post over the next ``days`` (nothing is posted)."""
    return await _forecast(days, fresh=fresh)


@router.get("/calendar")
async def get_calendar(
    week: int = Query(0, ge=0, lt=calendar.WEEKS),
    fresh: bool = False,
    quick: bool = False,
) -> dict[str, Any]:
    """A week from today (or the one after): each day's posts, and what waits."""
    with _forecast_errors():
        return await calendar.payload(week, fresh=fresh, quick=quick)


class Move(BaseModel):
    """``at`` is local time or ISO, ``null`` gives the post back to its rhythm.

    ``shown``: the time each planned post had on the page.
    """

    content_id: str
    at: str | None = None
    shown: dict[str, str] = Field(default_factory=dict, max_length=SHOWN_MAX)
    week: int = Field(default=0, ge=0, lt=calendar.WEEKS)

    @field_validator("shown")
    @classmethod
    def _times(cls, value: dict[str, str]) -> dict[str, str]:
        found = {key: parse_utc(when) for key, when in value.items()}
        if None in found.values():
            raise ValueError("every shown post needs a time")
        return {key: at.isoformat() for key, at in found.items() if at}


class TimeBefore(BaseModel):
    """A draft and the time to put back."""

    content_id: str
    at: str | None = None
    kept: bool = False


class UndoMove(BaseModel):
    """What a move answered as ``undo``."""

    times: list[TimeBefore] = Field(max_length=SHOWN_MAX)
    week: int = Field(default=0, ge=0, lt=calendar.WEEKS)


@contextmanager
def _forecast_errors() -> Iterator[None]:
    try:
        yield
    except calendar.BadTime as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except NotSchedulable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (RuntimeError, TimeoutError) as exc:
        logger.exception("forecast failed")
        raise HTTPException(status_code=500, detail=FORECAST_FAILED_DETAIL) from exc


@router.post("/calendar/move")
async def move_post(payload: Move) -> dict[str, Any]:
    """Move a post; the others keep their day and window if they can (M50)."""
    with _forecast_errors():
        week = await calendar.move(
            payload.content_id, payload.at, payload.shown, payload.week
        )
    if week is None:
        raise HTTPException(status_code=404, detail="unknown content")
    return week


@router.post("/calendar/undo")
async def undo_move(payload: UndoMove) -> dict[str, Any]:
    """Take a move back, with the times it gave to other posts."""
    with _forecast_errors():
        times = [entry.model_dump() for entry in payload.times]
        return await calendar.undo_move(times, payload.week)


@router.get("/history")
def get_history(
    days: int = Query(DEFAULT_DAYS, ge=1, le=history.MAX_DAYS),
    technical: bool = False,
) -> dict[str, Any]:
    """What happened in the last ``days``, newest first; all of it if technical."""
    return history.payload(days, technical=technical)
