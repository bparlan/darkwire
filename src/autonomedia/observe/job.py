"""Read the operator's own posts and refresh the cards; the weekly job (M29).

:func:`observe` reads one platform's last 90 days through its API client's
``history`` call and stores them; :func:`refresh_cards` re-runs the rules over
everything stored. The worker job ``observe`` does both for each platform
whose last read is a week old, so the cards evolve with new posts.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from autonomedia import apis
from autonomedia.core import events, jobs
from autonomedia.core.config import settings
from autonomedia.observe import rules, store

logger = logging.getLogger("autonomedia.observe")

JOB_KIND = "observe"
#: Days between two reads of the same platform.
OBSERVE_EVERY_DAYS = 7
#: Hours before a read that failed is tried again (audit v3.0 B5).
OBSERVE_RETRY_HOURS = 6


def platforms() -> list[str]:
    """Platforms with credentials whose API client can read the account's history."""
    return [
        p
        for p, client in apis.clients().items()
        if hasattr(client, "history") and client.missing() is None
    ]


def refresh_cards() -> dict[str, int]:
    """Re-run the rules over every stored post and sync the cards."""
    from autonomedia.core.database import list_brands

    found = rules.cards(
        store.platform_posts(),
        current_windows=settings.posting_windows,
        timezone=settings.timezone,
        brands=list_brands(include_archived=True),
        hints=settings.rewrite_hints,
    )
    return store.sync_cards(found)


def _history_reader(platform: str) -> tuple[Any, str]:
    """The platform's ``history`` call, or ``None`` and why it cannot be read."""
    client_api = apis.clients().get(platform)
    reader = getattr(client_api, "history", None)
    if client_api is None or reader is None:
        return None, "this platform has no history reader"
    if (missing := client_api.missing()) is not None:
        return None, f"not connected: {missing}"
    return reader, ""


async def observe(
    platform: str, *, transport_override: httpx.AsyncBaseTransport | None = None
) -> dict[str, Any]:
    """Read and store one platform's own posts of the last 90 days; never raises.

    Returns:
        ``{"platform", "at", "stored", "errors"}``; a failed read is named in
        ``errors`` and stored as the last read either way.
    """
    now = datetime.now(UTC)
    result: dict[str, Any] = {
        "platform": platform,
        "at": now.isoformat(),
        "stored": 0,
        "errors": [],
    }
    # Building the clients and ``missing()`` read token files: off the loop
    # (audit v3.0 E2).
    reader, problem = await asyncio.to_thread(_history_reader, platform)
    if reader is None:
        result["errors"].append(problem)
    else:
        try:
            async with apis.http_client(transport_override) as client:
                found = await reader(client, now - timedelta(days=store.OBSERVE_DAYS))
            result["stored"] = await asyncio.to_thread(
                store.save_posts, platform, found
            )
        except Exception as exc:  # noqa: BLE001 - a read never breaks the worker
            logger.warning("observe read failed", extra={"platform": platform})
            result["errors"].append(f"{type(exc).__name__}: {exc}")

    def finish() -> None:
        store.prune(now=now)
        store.record_read(platform, result)
        events.record(
            "observe.read",
            platform=platform,
            stored=result["stored"],
            errors=result["errors"],
        )

    await asyncio.to_thread(finish)
    return result


def _due(platform: str, now: datetime) -> bool:
    """A week after a clean read; :data:`OBSERVE_RETRY_HOURS` after a failed one."""
    last = store.last_read(platform)
    try:
        at = datetime.fromisoformat(str((last or {}).get("at")))
    except ValueError:
        return True
    wait = (
        timedelta(hours=OBSERVE_RETRY_HOURS)
        if (last or {}).get("errors")
        else timedelta(days=OBSERVE_EVERY_DAYS)
    )
    return now - at >= wait


def plan() -> dict[str, Any]:
    """Queue a read for each readable platform never read or read a week ago.

    Returns:
        ``{"queued": n}``, not counting platforms whose job was already active.
    """
    now = datetime.now(UTC)
    queued = sum(
        1
        for p in platforms()
        if _due(p, now) and jobs.enqueue(JOB_KIND, p, {"platform": p}) is not None
    )
    return {"queued": queued}


def ready() -> bool:
    """Whether observe jobs may run now: always ``True``."""
    return True


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Run one observe job: read the platform, then refresh the cards."""
    platform = str(job["payload"].get("platform") or job["key"])
    result = await observe(platform)
    result["cards"] = await asyncio.to_thread(refresh_cards)
    return result


__all__ = [
    "JOB_KIND",
    "OBSERVE_EVERY_DAYS",
    "OBSERVE_RETRY_HOURS",
    "handle",
    "observe",
    "plan",
    "platforms",
    "ready",
    "refresh_cards",
]
