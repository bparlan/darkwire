"""The Calendar (M40S1), its forecast (P5.4) and its history (M40S2)."""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from autonomedia import calendar, history
from autonomedia.forecast import DEFAULT_DAYS, MAX_DAYS
from autonomedia.timeline import future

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


@router.get("/history")
def get_history(
    days: int = Query(DEFAULT_DAYS, ge=1, le=history.MAX_DAYS),
    technical: bool = False,
) -> dict[str, Any]:
    """What happened in the last ``days``, newest first; all of it if technical."""
    return history.payload(days, technical=technical)
