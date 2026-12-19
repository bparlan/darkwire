"""Operator settings: read, save (all or nothing) and reset.

The payload is ``registry.describe()``; the Settings page renders it as-is,
so a new registry entry appears in the UI without frontend changes.
"""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from autonomedia.core.config import registry

router = APIRouter(prefix="/settings", tags=["settings"])


class SettingsUpdate(BaseModel):
    """Request body for saving settings: a map of setting key to new value."""

    values: dict[str, Any]


@router.get("")
def read_settings() -> dict[str, Any]:
    """Return every setting with its live value, as the Settings page renders it."""
    return registry.describe()


@router.put("")
def save_settings(payload: SettingsUpdate) -> dict[str, Any]:
    """Validate and save the given settings all or nothing; returns every setting.

    Raises:
        HTTPException: 422 with ``{"errors": {key: reason}}`` when any value is
            refused; nothing is saved in that case.
    """
    try:
        registry.save(payload.values)
    except registry.SettingsError as exc:
        raise HTTPException(status_code=422, detail={"errors": exc.errors}) from exc
    return registry.describe()


@router.delete("/{key}")
def reset_setting(key: str) -> dict[str, Any]:
    """Drop a setting's saved value so the environment or default applies again.

    Returns every setting, as ``GET /settings`` does.

    Raises:
        HTTPException: 404 when ``key`` is not a known setting.
    """
    try:
        registry.reset(key)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"unknown setting: {key}") from None
    return registry.describe()
