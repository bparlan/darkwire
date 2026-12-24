"""Read the site's list, on request and once a day, and show it (M42S1)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from autonomedia.content.said import link_address
from autonomedia.core import events, jobs
from autonomedia.core.config import settings
from autonomedia.core.database import (
    FewerPosts,
    ideas_by_link,
    list_site_posts,
    runtime_json,
    sync_site_posts,
    update_runtime_json,
)
from autonomedia.core.timeutil import daily_due, parse_utc
from autonomedia.research import fetch
from autonomedia.site import feed

logger = logging.getLogger("autonomedia.site")

JOB_KIND = "site"
#: The last read: when, what it found, or why it failed.
READ_FLAG = "site_read"
#: Hours before the worker tries a read that failed again.
RETRY_HOURS = 6
#: The one refusal the operator can overrule: the list lost most of its posts.
FEWER = "fewer"


class ReadFailed(RuntimeError):
    """The list was not read; the known posts are as they were."""


def _reason(exc: Exception, site: str) -> str:
    """What went wrong, in one plain sentence."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{site} answered {exc.response.status_code} for {feed.LIST_PATH}"
    if isinstance(exc, TimeoutError | httpx.TimeoutException):
        return f"{site} did not answer in time"
    if isinstance(exc, httpx.HTTPError | OSError):
        return f"{site} could not be reached"
    return (str(exc).splitlines() or [type(exc).__name__])[0]


async def read(
    *, accept_fewer: bool = False, get: fetch.Getter | None = None
) -> dict[str, Any]:
    """Read the list now and store it; returns what :func:`overview` calls ``last``.

    ``accept_fewer`` stores also a list that lost most of its posts.

    Raises:
        ReadFailed: no address is set, or the list was not read or refused.
    """
    site = await asyncio.to_thread(lambda: settings.site_url)
    if not site:
        raise ReadFailed("set the site's address in Settings first")
    try:
        async with fetch.reader_client() as client:
            getter = get or fetch.http_getter(client, cached=False)
            data = await asyncio.wait_for(
                getter(site + feed.LIST_PATH), timeout=fetch.SOURCE_TIMEOUT
            )
        listed = feed.parse(data, site)
        counts = await asyncio.to_thread(
            sync_site_posts,
            listed.posts,
            feed.host_of(site),
            accept_fewer=accept_fewer,
        )
    except (httpx.HTTPError, OSError, ValueError) as exc:
        reason = _reason(exc, site)
        code = FEWER if isinstance(exc, FewerPosts) else None
        await asyncio.to_thread(_failed, site, reason, code)
        raise ReadFailed(reason) from exc
    return await asyncio.to_thread(_done, site, {**counts, "left_out": listed.left_out})


def _done(site: str, counts: dict[str, int]) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    last = {"site": site, "at": now, "read_at": now, "error": None, "code": None}
    data: dict[str, Any] = {**counts}
    events.record("site.read", **data)
    return update_runtime_json(READ_FLAG, lambda _: {**last, **counts})


def _failed(site: str, reason: str, code: str | None) -> None:
    logger.warning("the site's list was not read: %s", reason)
    now = datetime.now(UTC).isoformat()

    def change(stored: dict[str, Any]) -> dict[str, Any]:
        kept = stored if stored.get("site") == site else {}
        return {**kept, "site": site, "at": now, "error": reason, "code": code}

    update_runtime_json(READ_FLAG, change)
    events.record("site.failed", reason=reason)


def last_read(site: str) -> dict[str, Any] | None:
    """The last read of ``site``, good or not; ``None`` before the first."""
    stored = runtime_json(READ_FLAG)
    return stored if stored.get("site") == site else None


def overview() -> dict[str, Any]:
    """The site's posts as the page lists them, and how the last read went.

    Never shared first, then the newest. A post that left the site is listed
    only while an idea has its link.
    """
    site = settings.site_url
    if not site:
        return {"site": None, "last": None, "posts": []}
    ideas = {
        link_address(link): idea
        for link, idea in reversed(ideas_by_link())  # the newest one stays
    }
    posts = []
    for row in list_site_posts():
        if feed.host_of(row["url"]) != feed.host_of(site):
            continue
        idea = ideas.get(link_address(row["url"]))
        if row["gone_at"] is None or idea:
            posts.append({**row, "idea": idea})
    posts.sort(key=lambda post: (post["date"], post["name"]), reverse=True)
    posts.sort(key=lambda post: post["idea"] is not None)
    return {"site": site, "last": last_read(site), "posts": posts}


# --- the job --------------------------------------------------------------------
def _due(site: str, now: datetime) -> bool:
    last = last_read(site)
    if last is None:
        return True
    if last["error"]:
        at = parse_utc(last["at"])
        return at is None or now - at >= timedelta(hours=RETRY_HOURS)
    return daily_due(parse_utc(last.get("read_at")), now)


def plan(now: datetime | None = None) -> dict[str, Any]:
    """Queue a read when the list is a day old; never without an address."""
    site = settings.site_url
    if not site or not _due(site, now or datetime.now(UTC)):
        return {"queued": 0}
    return {"queued": int(jobs.enqueue(JOB_KIND, "list", {}) is not None)}


def ready() -> bool:
    return True


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Read the list; a failure is kept for the page and tried again later."""
    try:
        last = await read()
    except ReadFailed as exc:
        return {"error": str(exc)}
    return {"posts": last["posts"], "new": last["new"], "gone": last["gone"]}


__all__ = [
    "FEWER",
    "JOB_KIND",
    "ReadFailed",
    "handle",
    "last_read",
    "overview",
    "plan",
    "read",
    "ready",
]
