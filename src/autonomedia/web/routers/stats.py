"""``GET /api/stats``: posting and publishing statistics for Results."""

from typing import Any

from fastapi import APIRouter, Query

from autonomedia.stats import DEFAULT_DAYS, MAX_DAYS, collect

router = APIRouter()


@router.get("/stats")
def get_stats(
    days: int = Query(DEFAULT_DAYS, ge=1, le=MAX_DAYS, description="Window in days"),
) -> dict[str, Any]:
    """Read-only; a plain ``def`` so FastAPI runs it off the event loop."""
    return collect(days=days)
