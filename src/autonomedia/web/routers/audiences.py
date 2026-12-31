"""``/api/audiences``: who reads each platform, for the rewrites (M49).

Plain ``def`` routes: SQLite work runs in FastAPI's threadpool.
"""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from autonomedia.content import audiences
from autonomedia.core.config import PLATFORM_META
from autonomedia.core.database import BadAudience, save_audience
from autonomedia.web.validation import require_platform

router = APIRouter(prefix="/audiences", tags=["audiences"])


class AudienceText(BaseModel):
    """The prompt; an empty one turns the platform's audience off."""

    text: str


@router.get("")
def read_audiences() -> dict[str, Any]:
    """Every platform with its audience, the suggestion and earlier versions."""
    return audiences.overview()


@router.put("/{platform}")
def put_audience(platform: str, payload: AudienceText) -> dict[str, Any]:
    """Save one platform's audience; returns that platform's row."""
    require_platform(platform, allowed=list(PLATFORM_META), status_code=404)
    try:
        save_audience(platform, payload.text)
    except BadAudience as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    rows = audiences.overview()["platforms"]
    return next(row for row in rows if row["platform"] == platform)
