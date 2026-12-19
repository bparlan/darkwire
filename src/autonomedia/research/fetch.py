"""Fetch the enabled sources concurrently; a failing source never stops a run.

Each source gets ``SOURCE_TIMEOUT`` seconds for all its URLs. A response is
cached by the hash of its URL for ``CACHE_MINUTES`` (``runtime/research_cache``
beside the database), so two clicks in a row do not hit the feeds twice. Only
GET requests with a plain, descriptive User-Agent and no cookies are made.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

import httpx

from autonomedia.core.config import settings
from autonomedia.research.sources import SOURCES, Item, Params

logger = logging.getLogger("autonomedia.research")

SOURCE_TIMEOUT = 20.0
CACHE_MINUTES = 30
MAX_BYTES = 2_000_000
USER_AGENT = "desktop-feed-reader/1.0 (personal use; a few requests a day)"

Getter = Callable[[str], Awaitable[bytes]]


def cache_dir() -> Path:
    """Return the folder for cached responses, next to the database file."""
    return settings.db_path.parent / "research_cache"


def _cache_path(url: str) -> Path:
    return cache_dir() / f"{hashlib.sha256(url.encode()).hexdigest()}.bin"


def _cached(url: str) -> bytes | None:
    path = _cache_path(url)
    try:
        if time.time() - path.stat().st_mtime < CACHE_MINUTES * 60:
            return path.read_bytes()
    except OSError:
        return None
    return None


def _store(url: str, data: bytes) -> None:
    try:
        cache_dir().mkdir(parents=True, exist_ok=True)
        _cache_path(url).write_bytes(data)
    except OSError:
        logger.warning("research cache not written", extra={"url": url})


def prune_cache() -> int:
    """Delete cached responses older than the cache window; return how many."""
    removed = 0
    cutoff = time.time() - CACHE_MINUTES * 60
    for path in cache_dir().glob("*.bin") if cache_dir().exists() else []:
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def http_getter(client: httpx.AsyncClient) -> Getter:
    """Build a ``Getter`` that fetches through ``client`` with a disk cache.

    A response cached less than ``CACHE_MINUTES`` ago is returned without a
    request; otherwise the fresh body is cached before it is returned.

    Args:
        client: The HTTP client the getter sends its requests with.

    Returns:
        An async function from URL to response bytes. It raises
        ``httpx.HTTPStatusError`` on an error status and ``ValueError`` when
        the body is larger than ``MAX_BYTES``.
    """

    async def get(url: str) -> bytes:
        cached = _cached(url)
        if cached is not None:
            return cached
        response = await client.get(url)
        response.raise_for_status()
        data = response.content
        if len(data) > MAX_BYTES:
            raise ValueError(f"response over {MAX_BYTES} bytes")
        _store(url, data)
        return data

    return get


async def _one(
    key: str, params: Params, get: Getter, limit: int
) -> tuple[list[Item], dict[str, Any]]:
    source = SOURCES[key]
    urls = source.urls(params)
    if not urls:
        return [], {"ok": True, "items": 0, "note": "nothing to search for"}

    async def read_all() -> list[Item]:
        found: list[Item] = []
        for url in urls:
            found.extend(source.parse(await get(url), url))
        return found

    items = await asyncio.wait_for(read_all(), timeout=SOURCE_TIMEOUT)
    items.sort(key=lambda item: (-(item.signal or 0), item.rank))
    kept = items[:limit]
    return kept, {"ok": True, "items": len(kept), "fetched": len(items)}


async def fetch_all(
    keys: Iterable[str],
    params: Params,
    *,
    get: Getter | None = None,
    limit: int = 30,
) -> tuple[list[Item], dict[str, dict[str, Any]]]:
    """Items from every source in ``keys``, and per-source stats.

    A source that raises or times out yields no items and
    ``{"ok": False, "error": ...}``; the others are unaffected.
    """
    wanted = [key for key in SOURCES if key in set(keys)]

    async def run(getter: Getter) -> list[Any]:
        gathered: list[Any] = await asyncio.gather(
            *(_one(key, params, getter, limit) for key in wanted),
            return_exceptions=True,
        )
        return gathered

    if get is None:
        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(SOURCE_TIMEOUT / 2),
            follow_redirects=True,
        ) as client:
            results = await run(http_getter(client))
    else:
        results = await run(get)

    items: list[Item] = []
    stats: dict[str, dict[str, Any]] = {}
    for key, result in zip(wanted, results, strict=True):
        if isinstance(result, BaseException):
            reason = (
                f"timed out after {SOURCE_TIMEOUT:.0f} s"
                if isinstance(result, TimeoutError)
                else f"{type(result).__name__}: {str(result).splitlines()[0]}"
            )
            stats[key] = {"ok": False, "items": 0, "error": reason[:300]}
            continue
        found, stat = result
        items.extend(found)
        stats[key] = stat
    return items, stats


__all__ = ["CACHE_MINUTES", "USER_AGENT", "fetch_all", "prune_cache"]
