"""Connections router: the account plane shared by the rail and Platforms page.

One row per declared platform: the connectable ones first, then any name
declared in ``core.config.platforms`` without a session connector yet. Status is
never echoed from the stored ``connections.status`` column; it is derived from
the profile and its ``session.json`` on every read, so the rail and the
Platforms page always show the same live answer. Connect, refresh and remove
are the operator actions the Platforms page drives.
"""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from autonomedia import actions
from autonomedia.browser.connect import ConnectTimeoutError, connect, revoke
from autonomedia.browser.health import check_all
from autonomedia.core import sessions
from autonomedia.core.config import (
    CONNECTABLE_PLATFORMS,
    PLATFORM_META,
    registry,
    settings,
)
from autonomedia.core.database import async_list_connections
from autonomedia.core.status import PLANNED
from autonomedia.web.validation import require_platform

router = APIRouter(prefix="/connections", tags=["connections"])
logger = logging.getLogger(__name__)


class ConnectRequest(BaseModel):
    """Request body for connecting a platform: the account handle."""

    handle: str


class SwitchRequest(BaseModel):
    """Request body for turning a platform on or off."""

    on: bool


class PlatformSettings(BaseModel):
    """Request body for a platform's own settings; what is left out stays."""

    daily_limit: int | None = None
    through: Literal["api", "browser"] | None = None
    notes: str | None = None


def _meta_fields(platform: str) -> dict[str, Any]:
    """The roster copy the rail and the platform cards render."""
    spec = PLATFORM_META[platform]
    return {
        "label": spec.label,
        "blurb": spec.blurb,
        "handle_placeholder": spec.handle_placeholder,
    }


def _row(platform: str, connection: dict[str, Any] | None = None) -> dict[str, Any]:
    """One platform's account, from the single session truth."""
    state = sessions.session_state(platform, connection=connection)
    return {
        "platform": platform,
        **_meta_fields(platform),
        "connectable": True,
        "on": platform in settings.publishable_platforms,
        "settings": registry.platform_settings(platform),
        "profile_path": state["profile_path"],
        "status": state["status"],
        "state_reason": state["reason"],
        "state_source": state["source"],
        "age_hours": state["age_hours"],
        "handle": state["handle"],
        "verified_at": state["verified_at"],
        "transport": state.get("transport", "browser"),
        "via": state.get("via", ""),
    }


def _planned_row(platform: str) -> dict[str, Any]:
    """A declared platform with no connector: shown, never operable."""
    return {
        "platform": platform,
        **_meta_fields(platform),
        "connectable": False,
        "profile_path": None,
        "status": PLANNED,
        "handle": None,
        "verified_at": None,
    }


async def _roster() -> list[dict[str, Any]]:
    rows = {row["platform"]: row for row in await async_list_connections()}
    # Session state reads profile files and runtime flags per platform: off the
    # event loop, since the dashboard polls this every 60 s.
    roster = await asyncio.to_thread(
        lambda: [
            _row(platform, rows.get(platform))
            for platform in sorted(CONNECTABLE_PLATFORMS)
        ]
    )
    roster.extend(
        _planned_row(platform)
        for platform, spec in PLATFORM_META.items()
        if not spec.connectable
    )
    return roster


@router.get("")
async def list_connections() -> list[dict[str, Any]]:
    """Return each supported platform with its live status and account."""
    return await _roster()


@router.post("/health")
async def connection_health() -> dict[str, Any]:
    """Probe the connected profiles against their platforms.

    A POST: each probe launches a headless browser (read-only on the
    platform, but not free of effects here), so a GET must not trigger it.
    """
    results = await check_all()
    await asyncio.to_thread(sessions.record_probes, results)
    return {"checked_at": datetime.now(UTC).isoformat(), "results": results}


@router.post("/{platform}/connect")
async def connect_platform(platform: str, request: ConnectRequest) -> dict[str, Any]:
    """Log in once through a headed browser and record the session."""
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS)
    handle = request.handle.strip()
    if not handle:
        raise HTTPException(status_code=422, detail="a handle is required to connect")
    try:
        await connect(platform, handle=handle)
    except ConnectTimeoutError as exc:
        raise HTTPException(status_code=408, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await asyncio.to_thread(_row, platform)


@router.post("/{platform}/refresh")
async def refresh_platform(platform: str) -> dict[str, Any]:
    """Check one platform against the platform itself and store the verdict.

    Opens one headless browser on the profile (read-only, as every probe).
    """
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS)
    await sessions.check_now(platform)
    return await asyncio.to_thread(_row, platform)


@router.post("/{platform}/switch")
def switch_platform(platform: str, request: SwitchRequest) -> dict[str, Any]:
    """Turn a platform on or off: whether Darkwire may publish there.

    Off, it never posts, raises no alerts and gets no reserve rewrites; its
    sign-in and drafts stay. On still needs a confirmed first post.
    """
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS)
    registry.switch_platform(platform, request.on)
    return _row(platform)


@router.put("/{platform}/settings")
def change_settings(platform: str, request: PlatformSettings) -> dict[str, Any]:
    """Change this platform's daily limit, posting route or writing notes.

    Only the parts given change, and only for this platform; all or nothing.
    """
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS)
    try:
        registry.set_platform(platform, **request.model_dump(exclude_none=True))
    except registry.SettingsError as exc:
        reason = "; ".join(exc.errors.values())
        raise HTTPException(status_code=422, detail=reason) from exc
    return _row(platform)


@router.delete("/{platform}")
async def remove_platform(platform: str, confirm: bool = False) -> dict[str, Any]:
    """Wipe one platform's profile, session and stored API credentials.

    ``confirm`` is mandatory. The stored API credentials go through the
    ``connect.forget`` action, so the scheduler stops posting through the API
    too (audit v3.0 C2); the answer's ``forgotten`` says whether ``.env``
    still connects the platform.
    """
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS)
    if not confirm:
        raise HTTPException(status_code=400, detail="removal requires confirm=true")
    rows = await async_list_connections()
    row = next((r for r in rows if r["platform"] == platform), None)
    # Anchored at the project like the path the UI shows (audit v2.0 C2): a
    # bare relative path would be read against the cwd (``/`` under launchd).
    profile_path = sessions.profile_path(platform, row)
    if not removable_profile(platform, profile_path):
        logger.warning("refused to remove %s profile at %s", platform, profile_path)
        raise HTTPException(
            status_code=409,
            detail="the recorded profile is outside the browser data directory",
        )
    await asyncio.to_thread(revoke, platform, profile_path)  # rmtree
    forgotten = await asyncio.to_thread(
        actions.run, "connect.forget", {"platform": platform}, origin="operator"
    )
    return {**await asyncio.to_thread(_row, platform), "forgotten": forgotten}


def removable_profile(platform: str, path: Path) -> bool:
    """Whether ``path`` is safe to wipe: inside the browser data dir.

    Either strictly below ``settings.browser_data_dir`` or at or below the
    platform's own ``<PLATFORM>_BROWSER_DATA_DIR`` override; never the data
    dir itself, the project or anything else a stored row might name.
    """
    target = path.resolve()
    root = settings.browser_data_dir.resolve()
    if target != root and target.is_relative_to(root):
        return True
    own = settings.profile_dir(platform).resolve()
    return own != root and target.is_relative_to(own)
