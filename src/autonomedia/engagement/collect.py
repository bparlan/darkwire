"""Read engagement through the official APIs: numbers per post, and the inbox.

A platform takes part when its API credentials are set in ``.env``, whether
or not it also publishes through the API: reading is harmless. One ``sync``
per platform reads the numbers of posts published within the engagement
window and the newest replies, mentions and quotes. The first read of a
platform stores the inbox it finds as already read (that backlog was seen on
the platform); later reads add unread items. A step that fails is
recorded and the other step still runs; a refusal here never changes the
platform's session or halts publishing.

The worker plans one ``engagement`` job per platform every
``engagement_interval_minutes``; Refresh on the Stats or Inbox page queues them
at once.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from autonomedia import apis
from autonomedia.core import jobs
from autonomedia.core.config import settings
from autonomedia.engagement import store

logger = logging.getLogger("autonomedia.engagement")

JOB_KIND = "engagement"
_MASTODON_ID = re.compile(r"/(\d+)/?$")
_BLUESKY_URL = re.compile(r"bsky\.app/profile/([^/]+)/post/([^/?#]+)")


def platforms() -> list[str]:
    """API platforms whose credentials are set."""
    return [p for p, client in apis.clients().items() if client.missing() is None]


def derive_id(platform: str, url: str | None) -> str | None:
    """The platform id of an older post that predates ``external_id``."""
    if not url:
        return None
    if platform == "mastodon":
        match = _MASTODON_ID.search(url)
        return match.group(1) if match else None
    if platform == "bluesky":
        match = _BLUESKY_URL.search(url)
        own = settings.bluesky_handle.lower()
        if match and match.group(1).lower() in (own, f"@{own}"):
            return match.group(2)
    return None


def _explain(exc: Exception) -> str:
    if isinstance(exc, apis.AuthError):
        return f"refused: {exc} (check the token's permissions)"
    return f"{type(exc).__name__}: {exc}"


async def sync(
    platform: str, *, transport_override: httpx.AsyncBaseTransport | None = None
) -> dict[str, Any]:
    """Read numbers and inbox for one platform; never raises."""
    client_api = apis.clients()[platform]
    result: dict[str, Any] = {
        "platform": platform,
        "at": datetime.now(UTC).isoformat(),
        "posts": 0,
        "metrics": None,
        "inbox_new": None,
        "errors": [],
    }
    gap = client_api.missing()
    if gap:
        result["errors"].append(gap)
        store.record_sync(platform, result)
        return result
    # The first read of a platform brings its backlog: stored as read.
    first_read = store.last_sync(platform) is None
    posts = store.recent_posts(platform, settings.engagement_window_days)
    by_id: dict[str, int] = {}
    for post in posts:
        external = post["external_id"] or derive_id(platform, post["published_url"])
        if external:
            by_id[external] = int(post["id"])
    result["posts"] = len(by_id)
    async with apis.http_client(transport_override) as client:
        try:
            found = await client_api.metrics(client, list(by_id))
            for external, numbers in found.items():
                store.save_metrics(by_id[external], platform, numbers)
            result["metrics"] = len(found)
        except (apis.ApiError, httpx.HTTPError, KeyError, ValueError) as exc:
            result["errors"].append(f"numbers: {_explain(exc)}")
        try:
            items = await client_api.inbox(client, list(by_id))
            result["inbox_new"] = store.save_inbox(
                platform, items, by_id, as_read=first_read
            )
            result["backlog"] = first_read
        except (apis.ApiError, httpx.HTTPError, KeyError, ValueError) as exc:
            result["errors"].append(f"inbox: {_explain(exc)}")
    store.record_sync(platform, result)
    logger.info(
        "engagement read",
        extra={k: result[k] for k in ("platform", "posts", "metrics", "inbox_new")},
    )
    if result["errors"]:
        logger.warning(
            "engagement read incomplete",
            extra={"platform": platform, "errors": result["errors"]},
        )
    return result


# --- job hooks -------------------------------------------------------------------
def _due(platform: str, now: datetime) -> bool:
    minutes = settings.engagement_interval_minutes
    if minutes <= 0:
        return False
    last = store.last_sync(platform)
    try:
        at = datetime.fromisoformat(str((last or {}).get("at")))
    except ValueError:
        return True
    return now - at >= timedelta(minutes=minutes)


def plan() -> dict[str, Any]:
    """Queue an engagement job for each platform with credentials whose read is due.

    Nothing is due when ``engagement_interval_minutes`` is zero or less.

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
    """Whether engagement jobs may run now: always ``True``."""
    return True


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Run one engagement job: :func:`sync` the platform in its payload (or key).

    Returns:
        The sync result, or ``{"platform": ..., "skipped": True}`` for a
        platform with no API client.
    """
    platform = str(job["payload"].get("platform") or job["key"])
    if platform not in apis.clients():
        return {"platform": platform, "skipped": True}
    return await sync(platform)


def queue_now() -> list[str]:
    """Queue a read for every platform now; return the platforms queued."""
    return [p for p in platforms() if jobs.enqueue(JOB_KIND, p, {"platform": p})]


def status() -> list[dict[str, Any]]:
    """The last read per platform, for the dashboard."""
    return [
        {"platform": p, **(store.last_sync(p) or {"at": None, "errors": []})}
        for p in platforms()
    ]


__all__ = [
    "JOB_KIND",
    "derive_id",
    "handle",
    "plan",
    "platforms",
    "queue_now",
    "ready",
    "status",
    "sync",
]
