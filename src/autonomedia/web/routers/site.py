"""``/api/site``: the posts of the operator's website (M42S1)."""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from autonomedia.site import job

router = APIRouter(prefix="/site", tags=["site"])


class Refresh(BaseModel):
    """``accept_fewer``: use the list although it lost most of its posts."""

    accept_fewer: bool = False


@router.get("/posts")
def posts() -> dict[str, Any]:
    """The site's posts, whether each is an idea already, and the last read."""
    return job.overview()


@router.post("/refresh")
async def refresh(payload: Refresh) -> dict[str, Any]:
    """Read the site's list now; 502 with the reason when that failed."""
    try:
        return await job.read(accept_fewer=payload.accept_fewer)
    except job.ReadFailed as exc:
        raise HTTPException(502, str(exc)) from None
