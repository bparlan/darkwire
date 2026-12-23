"""The Calendar (M40S1) and the Timeline (P5.4): the forecast and past events."""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from autonomedia import calendar
from autonomedia.forecast import DEFAULT_DAYS, MAX_DAYS
from autonomedia.timeline import future, past

router = APIRouter()
logger = logging.getLogger(__name__)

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
) -> dict[str, Any]:
    """A week from today (or the one after): each day's posts, and what waits."""
    try:
        return await calendar.payload(week, fresh=fresh)
    except (RuntimeError, TimeoutError) as exc:
        logger.exception("forecast failed")
        raise HTTPException(status_code=500, detail=FORECAST_FAILED_DETAIL) from exc


@router.get("/timeline")
async def get_timeline(
    days: int = Query(DEFAULT_DAYS, ge=1, le=MAX_DAYS),
    fresh: bool = False,
) -> dict[str, Any]:
    """The last ``days`` of events, and the forecast for the next ``days``."""
    ahead = await _forecast(days, fresh=fresh)
    return {
        "days": days,
        "past": await asyncio.to_thread(past, days),
        "forecast": ahead,
    }
