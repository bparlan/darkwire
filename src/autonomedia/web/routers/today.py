"""The Today page (M37S1): what posts next and what went out."""

from typing import Any

from fastapi import APIRouter

from autonomedia.today import payload

router = APIRouter()


@router.get("/today")
async def get_today(fresh: bool = False) -> dict[str, Any]:
    """The next posts and the last day's; the cards come with ``/api/rail``."""
    return await payload(fresh=fresh)
