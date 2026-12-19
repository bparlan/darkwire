# src/autonomedia/web/routers/health.py

"""Health route: version and per-section system status for the rail."""

from fastapi import APIRouter

from autonomedia import __version__
from autonomedia.checks.healthcheck import get_health_status
from autonomedia.core.status import UNKNOWN

router = APIRouter()

SECTIONS = ("db", "runtime", "tests", "src")


@router.get("/health")
async def health_check() -> dict[str, str]:
    """System health for the rail; a failing section degrades, never 500s."""
    payload = {
        "version": __version__,
        "increment": UNKNOWN,
        **dict.fromkeys(SECTIONS, UNKNOWN),
    }
    try:
        payload.update(await get_health_status())
    except Exception:
        pass
    return payload
