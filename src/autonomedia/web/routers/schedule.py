# src/autonomedia/web/routers/schedule.py

"""Scheduler routes: the queue view, operator mode, and halts."""

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from autonomedia.browser.health import check_all
from autonomedia.core import sessions
from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.scheduler import (
    halt_scheduler,
    reset_halt,
    schedule_view,
    select_next,
    set_mode,
)
from autonomedia.web.validation import REASON_MAX_CHARS

router = APIRouter()


class ModeRequest(BaseModel):
    """Request body that sets the scheduler mode: ``off``, ``dry`` or ``live``."""

    mode: Literal["off", "dry", "live"]


def _known_platform(value: str | None) -> str | None:
    if value is not None and value not in CONNECTABLE_PLATFORMS:
        raise ValueError(f"unknown platform: {value}")
    return value


class HaltRequest(BaseModel):
    """Request body for a halt: an optional reason and platform (none: all)."""

    reason: str | None = Field(default=None, max_length=REASON_MAX_CHARS)
    platform: str | None = None  # None halts everything

    _platform = field_validator("platform")(_known_platform)


class ClearHaltRequest(BaseModel):
    """Request body for clearing a halt: one platform, or none for the global one."""

    platform: str | None = None  # None clears the global halt

    _platform = field_validator("platform")(_known_platform)


async def _schedule(*, probe: bool) -> dict[str, Any]:
    health = None
    if probe:
        results = await check_all()
        await asyncio.to_thread(sessions.record_probes, results)
        health = {item["platform"]: item.get("live") is True for item in results}
    view = await asyncio.to_thread(schedule_view, health=health)
    return {
        **view,
        "health_probed": probe,
        "selected": select_next(view),
    }


@router.get("/schedule")
async def get_schedule(
    probe: bool = Query(False, description="Refused: probe with POST /probe"),
) -> dict[str, Any]:
    """Return the approved queue, next due instants and blocking reasons.

    Raises:
        HTTPException: 405 for ``probe=true``: a probe launches browsers, so
            it is ``POST /api/schedule/probe`` (a GET must not have effects).
    """
    if probe:
        raise HTTPException(
            status_code=405,
            detail="probing launches browsers; use POST /api/schedule/probe",
        )
    return await _schedule(probe=False)


@router.post("/schedule/probe")
async def probe_schedule() -> dict[str, Any]:
    """Probe the live sessions, then return the schedule decided with them."""
    return await _schedule(probe=True)


@router.post("/schedule/mode")
def set_scheduler_mode(payload: ModeRequest) -> dict[str, Any]:
    """Persist an operator mode; a running loop reads it on its next tick."""
    set_mode(payload.mode)
    view = schedule_view()
    return {**view, "selected": select_next(view)}


@router.post("/schedule/halt")
def halt_publishing(payload: HaltRequest | None = None) -> dict[str, Any]:
    """Halt everything, or one platform, until an operator clears it."""
    request = payload or HaltRequest()
    reason = halt_scheduler(request.reason, request.platform)
    return {"halted": reason, "platform": request.platform}


@router.post("/schedule/clear-halt")
def clear_halt_flag(payload: ClearHaltRequest | None = None) -> dict[str, Any]:
    """Clear one platform's halt, or the global one, after inspecting the cause."""
    request = payload or ClearHaltRequest()
    reset_halt(request.platform)
    return {"halted": False, "platform": request.platform}


@router.get("/schedule/next")
def get_next_scheduled() -> dict[str, Any] | None:
    """Return the next eligible content without probing or publishing."""
    return select_next(schedule_view())
