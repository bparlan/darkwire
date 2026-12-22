"""One session truth per platform (F5).

Before this module the runtime had two answers to "is this platform signed
in?": the ``session.json`` stamp written at connect (which goes stale after
24 h whatever the platform thinks) and the read-only probes (which proved
liveness but were never stored). The queue, the Platforms page, compose and
publish each picked one.

Now every caller asks :func:`session_state`. It takes the newest
*verification* of the platform:

* the login detected at connect (``session.json`` ``verified_at``), or
* the latest probe verdict with a definite answer, stored on the
  ``connections`` row (``status`` green/expired, ``last_check``),

and derives one status:

``uninitialized``  no session file: connect first.
``expired``        the newest verification is a probe the platform refused.
``green``          verified within ``session_max_age_hours``.
``stale``          verified once, but longer ago than that: it needs a check,
                   not a reconnect. It does not block the queue; a check runs
                   before anything is published.

Probes are recorded by :func:`record_probes` and run by :func:`probe_due`
(the maintenance job, which re-checks a platform once half of the max age has
passed) and :func:`ensure_live` (right before a publish).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from autonomedia.browser.session import read_session
from autonomedia.core import database, events
from autonomedia.core.config import CONNECTABLE_PLATFORMS, project_path, settings
from autonomedia.core.status import EXPIRED, GREEN, UNINITIALIZED
from autonomedia.core.timeutil import parse_utc

logger = logging.getLogger("autonomedia.sessions")

STALE = "stale"
# A publish proceeds without a fresh check when the platform was verified this
# recently; otherwise one browser opens to check it first.
PUBLISH_FRESH = timedelta(hours=1)

Prober = Callable[[list[str]], Awaitable[list[dict[str, Any]]]]


def _hours(delta: timedelta) -> float:
    return round(delta.total_seconds() / 3600, 1)


def profile_path(platform: str, connection: dict[str, Any] | None = None) -> Path:
    """The recorded profile, anchored at the project like every runtime path.

    Rows written before P0.3 hold paths relative to the project
    (``runtime/browser_profiles/x``); a login agent runs with ``/`` as its
    working directory, so a bare ``Path`` would find no profile at all.
    """
    stored = (connection or {}).get("profile_path")
    return project_path(stored) if stored else settings.profile_dir(platform)


def session_state(
    platform: str,
    *,
    now: datetime | None = None,
    connection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The single answer to "can this platform be used right now?"."""
    current = now or datetime.now(UTC)
    if connection is None:
        connection = database.get_connection(platform)
    path = profile_path(platform, connection)
    from autonomedia import apis  # local: apis imports config only

    if apis.uses_api(platform):
        return _api_state(platform, path, connection, current)
    session = read_session(path) or {}
    state: dict[str, Any] = {
        "platform": platform,
        "profile_path": str(path),
        "handle": session.get("handle"),
        "status": UNINITIALIZED,
        "reason": "not connected",
        "verified_at": None,
        "source": None,
        "age_hours": None,
    }
    if not session.get("handle"):
        return state

    candidates: list[tuple[datetime, str, str]] = []
    connected_at = parse_utc(session.get("verified_at"))
    if connected_at is not None:
        candidates.append((connected_at, GREEN, "connect"))
    checked_at = parse_utc((connection or {}).get("last_check"))
    probe_status = (connection or {}).get("status")
    if checked_at is not None and probe_status in (GREEN, EXPIRED):
        candidates.append((checked_at, str(probe_status), "probe"))
    if not candidates:
        state.update(status=STALE, reason="never verified")
        return state

    at, verdict, source = max(candidates, key=lambda item: item[0])
    age = max(timedelta(0), current - at)
    state.update(verified_at=at.isoformat(), source=source, age_hours=_hours(age))
    max_age = timedelta(hours=settings.session_max_age_hours)
    if verdict == EXPIRED:
        state.update(status=EXPIRED, reason="the platform refused the session")
    elif age <= max_age:
        via = "connected" if source == "connect" else "checked"
        state.update(status=GREEN, reason=f"{via} {_hours(age):g} h ago")
    else:
        state.update(status=STALE, reason=f"not verified for {_hours(age):g} h")
    return state


def _api_state(
    platform: str,
    path: Path,
    connection: dict[str, Any] | None,
    current: datetime,
) -> dict[str, Any]:
    """An official-API platform: credentials in .env, verified by an API call."""
    from autonomedia import apis

    state: dict[str, Any] = {
        "platform": platform,
        "profile_path": str(path),
        "handle": database.runtime_flag(f"api_handle:{platform}"),
        "status": UNINITIALIZED,
        "reason": "",
        "verified_at": None,
        "source": "api",
        "age_hours": None,
        "transport": apis.API,
        "via": apis.via(platform),
    }
    gap = apis.missing(platform)
    if gap:
        state["reason"] = gap
        return state
    # Only a check made through the API counts: a browser check from before
    # the platform was switched says nothing about its credentials.
    checked_at = parse_utc(database.runtime_flag(f"api_checked:{platform}"))
    refused_at = parse_utc(database.runtime_flag(f"api_refused:{platform}"))
    if refused_at is not None and (checked_at is None or refused_at >= checked_at):
        age = max(timedelta(0), current - refused_at)
        state.update(
            status=EXPIRED,
            reason=database.runtime_flag(f"api_refused_reason:{platform}")
            or "the API refused the credentials",
            verified_at=refused_at.isoformat(),
            age_hours=_hours(age),
        )
        return state
    if checked_at is None:
        state.update(status=STALE, reason="API credentials not checked yet")
        return state
    age = max(timedelta(0), current - checked_at)
    state.update(verified_at=checked_at.isoformat(), age_hours=_hours(age))
    if age <= timedelta(hours=settings.session_max_age_hours):
        state.update(status=GREEN, reason=f"API checked {_hours(age):g} h ago")
    else:
        state.update(status=STALE, reason=f"API not checked for {_hours(age):g} h")
    return state


def all_states(now: datetime | None = None) -> dict[str, dict[str, Any]]:
    """Every connectable platform's state from one ``connections`` read."""
    rows = {row["platform"]: row for row in database.list_connections()}
    return {
        platform: session_state(platform, now=now, connection=rows.get(platform))
        for platform in CONNECTABLE_PLATFORMS
    }


def usable(state: dict[str, Any]) -> bool:
    """Green or stale: worth opening a browser for (a stale one is checked)."""
    return state["status"] in (GREEN, STALE)


def record_probes(results: Iterable[dict[str, Any]]) -> None:
    """Store definite probe verdicts on ``connections`` and log changes as events.

    An unclear probe (``live`` is ``None``: the browser failed, the page was
    ambiguous) changes nothing: it is not evidence either way.
    """
    results = list(results)
    events.record_probe_results(results)
    # One read of every connection row, not one per platform (audit C3).
    connections = {row["platform"]: row for row in database.list_connections()}
    for result in results:
        live = result.get("live")
        if live is None:
            continue
        platform = str(result["platform"])
        connection = connections.get(platform)
        database.upsert_connection(
            platform,
            str(result.get("profile_path") or profile_path(platform, connection)),
            GREEN if live else EXPIRED,
            str(result.get("checked_at") or datetime.now(UTC).isoformat()),
        )


async def _default_prober(platforms: list[str]) -> list[dict[str, Any]]:
    """Probe each platform (read-only): an API call, or its browser profile."""
    from autonomedia import apis

    listed = await asyncio.to_thread(database.list_connections)
    rows = {row["platform"]: row for row in listed}

    async def one(platform: str) -> dict[str, Any]:
        if apis.uses_api(platform):
            return await apis.probe(platform)
        from autonomedia.browser.health import check_platform  # local: Chromium

        return await check_platform(
            platform, profile_dir=profile_path(platform, rows.get(platform))
        )

    return list(await asyncio.gather(*(one(p) for p in platforms)))


def probe_due(state: dict[str, Any], now: datetime) -> bool:
    """Re-check a usable session once half of the max age has passed."""
    if not usable(state):
        return False
    verified = parse_utc(state["verified_at"])
    if verified is None:
        return True
    half = timedelta(hours=settings.session_max_age_hours / 2)
    return now - verified >= half


async def run_probe_job(
    *, now: datetime | None = None, prober: Prober | None = None
) -> list[dict[str, Any]]:
    """Probe every connected platform that is due; record the verdicts."""
    current = now or datetime.now(UTC)
    # SQLite and settings reads run in a worker thread (audit v2.0 E1).
    due = await asyncio.to_thread(_due_platforms, current)
    if not due:
        return []
    results = await (prober or _default_prober)(due)
    await asyncio.to_thread(record_probes, results)
    logger.info(
        "session check",
        extra={
            "platforms": due,
            "live": {r["platform"]: r.get("live") for r in results},
        },
    )
    return results


async def check_now(platform: str, *, prober: Prober | None = None) -> dict[str, Any]:
    """Probe one platform now (the Platforms page's Check button)."""
    results = await (prober or _default_prober)([platform])
    return await asyncio.to_thread(_record_then_state, results, platform)


async def ensure_live(
    platform: str, *, now: datetime | None = None, prober: Prober | None = None
) -> dict[str, Any]:
    """Check one platform before a publish unless it was verified very recently.

    "Recently" means within ``PUBLISH_FRESH`` and after the machine last woke
    from sleep (``woke_at``, P5.1): a session may have lapsed while it slept.

    Returns the state after the check. A refused probe leaves it ``expired``,
    which also blocks it in the queue until the operator reconnects.
    """
    current = now or datetime.now(UTC)
    state, woke_raw = await asyncio.to_thread(_state_and_wake, platform, current)
    if not usable(state):
        return state
    verified = parse_utc(state["verified_at"])
    woke = parse_utc(woke_raw)
    fresh = (
        state["status"] == GREEN
        and verified is not None
        and current - verified <= PUBLISH_FRESH
        and (woke is None or verified >= woke)  # checked since the last wake
    )
    if fresh:
        return state
    results = await (prober or _default_prober)([platform])
    return await asyncio.to_thread(_record_then_state, results, platform)


def _due_platforms(current: datetime) -> list[str]:
    states = all_states(current)
    return [p for p, state in states.items() if probe_due(state, current)]


def _record_then_state(results: list[dict[str, Any]], platform: str) -> dict[str, Any]:
    record_probes(results)
    return session_state(platform)


def _state_and_wake(platform: str, current: datetime) -> tuple[dict[str, Any], Any]:
    return session_state(platform, now=current), database.runtime_flag("woke_at")
