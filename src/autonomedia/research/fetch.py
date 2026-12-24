"""Fetch the enabled sources concurrently; a failing source never stops a run.

Each source gets ``SOURCE_TIMEOUT`` seconds for all its URLs. A response is
cached by the hash of its URL for ``CACHE_MINUTES`` (``runtime/research_cache``
beside the database), so two clicks in a row do not hit the feeds twice. Only
GET requests with a plain, descriptive User-Agent and no cookies are made.

Every URL, and every redirect target, is checked before it is requested: it
must be http(s) and its host must resolve only to public addresses
(``core/netutil``), so a feed or a setting cannot point the reader at the
operator's own machine or network. Redirects are followed by hand, at most
``MAX_REDIRECTS``. A body is read as a stream and abandoned once it passes
``MAX_BYTES``. (A host that changes its DNS answer between the check and the
request is not caught; the reader only sends plain GETs and keeps no cookies.)
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import socket
import time
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

import httpx

from autonomedia.core.config import settings
from autonomedia.core.netutil import check_public_url, is_public_address
from autonomedia.research.sources import SOURCES, Item, Params

logger = logging.getLogger("autonomedia.research")

SOURCE_TIMEOUT = 20.0
CACHE_MINUTES = 30
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5
USER_AGENT = "desktop-feed-reader/1.0 (personal use; a few requests a day)"

Getter = Callable[[str], Awaitable[bytes]]
Resolver = Callable[[str], Awaitable[list[str]]]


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


async def resolve_addresses(host: str) -> list[str]:
    """Return the IP addresses ``host`` resolves to (without blocking the loop)."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def _vet(url: str, resolve: Resolver) -> None:
    """Raise ``ValueError`` unless ``url`` is http(s) to a public host."""
    host = check_public_url(url)
    addresses = [host] if is_public_address(host) else await resolve(host)
    if not addresses or not all(is_public_address(a) for a in addresses):
        raise ValueError(f"refusing {host}: it resolves to a non-public address")


async def _read_capped(response: httpx.Response) -> bytes:
    """Read the body as a stream; raise ``ValueError`` once it passes the cap."""
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise ValueError(f"response over {MAX_BYTES} bytes")
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > MAX_BYTES:
            raise ValueError(f"response over {MAX_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def reader_client() -> httpx.AsyncClient:
    """The client for public reads: no cookies kept, no redirects by itself."""
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(SOURCE_TIMEOUT / 2),
        follow_redirects=False,  # http_getter follows and vets them
    )


def http_getter(
    client: httpx.AsyncClient, *, resolve: Resolver | None = None, cached: bool = True
) -> Getter:
    """Build a ``Getter`` that fetches through ``client`` with a disk cache.

    A response cached less than ``CACHE_MINUTES`` ago is returned without a
    request; otherwise the fresh body is cached before it is returned. The
    client must not follow redirects itself: the getter follows them, vetting
    each target like the first URL.

    Args:
        client: The HTTP client the getter sends its requests with.
        resolve: Host-to-addresses lookup (default ``resolve_addresses``);
            tests pass a fake one.
        cached: Use and fill the disk cache; off for a list the operator refreshes.

    Returns:
        An async function from URL to response bytes. It raises
        ``httpx.HTTPStatusError`` on an error status and ``ValueError`` when
        a URL or redirect target is not a public http(s) URL, there are more
        than ``MAX_REDIRECTS`` redirects, or the body is larger than
        ``MAX_BYTES``.
    """
    lookup = resolve or resolve_addresses

    async def get(url: str) -> bytes:
        kept = _cached(url) if cached else None
        if kept is not None:
            return kept
        target = url
        for _ in range(MAX_REDIRECTS + 1):
            await _vet(target, lookup)
            async with client.stream("GET", target) as response:
                if response.is_redirect:
                    location = response.headers.get("location", "")
                    if not location:
                        raise ValueError("redirect without a Location header")
                    target = str(response.url.join(location))
                    continue
                response.raise_for_status()
                data = await _read_capped(response)
            if cached:
                _store(url, data)
            return data
        raise ValueError(f"more than {MAX_REDIRECTS} redirects")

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
        async with reader_client() as client:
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
                else f"{type(result).__name__}: {(str(result).splitlines() or [''])[0]}"
            )
            stats[key] = {"ok": False, "items": 0, "error": reason[:300]}
            continue
        found, stat = result
        items.extend(found)
        stats[key] = stat
    return items, stats


__all__ = [
    "CACHE_MINUTES",
    "MAX_BYTES",
    "MAX_REDIRECTS",
    "USER_AGENT",
    "fetch_all",
    "http_getter",
    "prune_cache",
    "reader_client",
    "resolve_addresses",
]
