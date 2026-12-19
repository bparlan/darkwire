"""Operator flows that establish or drop a platform session.

``connect`` opens the platform's persistent profile headed and waits until the
platform itself hands out a session cookie, so the operator's own login is the
only way in: the runtime never types into credential fields or clicks a
sign-in control. On detection it records the deterministic fingerprint in
``session.json`` and marks the connection ``green``. ``revoke`` wipes the
profile and the session file and returns the platform to ``uninitialized``.
"""

import asyncio
import shutil
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from autonomedia.browser.provider import BrowserProvider
from autonomedia.browser.session import (
    connection_status,
    delete_session,
    write_session,
)
from autonomedia.core.config import PLATFORM_META, settings
from autonomedia.core.database import upsert_connection
from autonomedia.core.status import UNINITIALIZED

ProviderFactory = Callable[..., Any]

# Connect opens the sign-in surface directly where the platform's home page is
# an onboarding funnel. X serves its sign-in form at this route; its home page
# drops a signed-out browser into the new-account knowledge check instead.
CONNECT_URLS: dict[str, str] = {
    "x": "https://x.com/i/flow/login",
}

# Cookies each platform only sets once the operator really is signed in.
# Declared with the rest of the platform in ``core.config.platforms``.
SESSION_COOKIES: dict[str, tuple[str, ...]] = {
    name: spec.session_cookies
    for name, spec in PLATFORM_META.items()
    if spec.session_cookies
}


# Mastodon's web UI authenticates with server-side session cookies, not an
# access token we can read, so verify_credentials is not an option: it answers
# 401 for a browser that is signed in. Ask the server's own gate instead. The
# deck is the authenticated entry point; a signed-in session is served it (200)
# and a guest is bounced to the landing page (302). Cookies alone prove nothing.
MASTODON_ENTRY_PATH = "/deck/"
MASTODON_PROBE_TIMEOUT_MS = 10_000

# bsky.app signs in through AT Protocol OAuth and keeps the session in
# IndexedDB, out of reach of page script. Earlier web builds mirrored the
# account's DID into localStorage; the current Expo app does not (a guest
# visit on 2026-12-13 carried only ``bsky_device\\*`` keys and the bundle has
# no OAuth storage key at all). The signed-in shell is the other proof: only a
# signed-in account renders Notifications, Chat and My Profile, and a guest
# root renders none of them. Either signal counts; the DID must still be a DID.
BLUESKY_SUB_KEY = "@@atproto/oauth-client-browser(sub)"
BLUESKY_DID_PREFIX = "did:"
BLUESKY_SIGNED_IN_NAV = ("Notifications", "Chat", "My Profile")
BLUESKY_SIGNED_IN_JS = (
    "() => {"
    f" const sub = localStorage.getItem({BLUESKY_SUB_KEY!r});"
    f" if (typeof sub === 'string' && sub.startsWith({BLUESKY_DID_PREFIX!r}))"
    " return true;"
    f" return [{', '.join(map(repr, BLUESKY_SIGNED_IN_NAV))}]"
    '.some((name) => !!document.querySelector(`[aria-label="${name}"]`));'
    "}"
)


class ConnectTimeoutError(RuntimeError):
    """Raised when the operator never completes the login within the window."""


async def mastodon_signed_in(page: Any, base_url: str) -> bool:
    """Return True when the instance keeps a signed-in session out of the guest gate."""
    if page is None:
        return False
    try:
        response = await page.request.get(
            base_url.rstrip("/") + MASTODON_ENTRY_PATH,
            max_redirects=0,
            timeout=MASTODON_PROBE_TIMEOUT_MS,
        )
    except Exception:  # noqa: BLE001 - the page or the network may be mid-flight
        return False
    return bool(response.status == 200)


async def bluesky_signed_in(page: Any) -> bool:
    """Return True when bsky.app's shell shows the operator's signed-in account."""
    if page is None:
        return False
    try:
        return bool(await page.evaluate(BLUESKY_SIGNED_IN_JS))
    except Exception:  # noqa: BLE001 - the page may be mid-redirect
        return False


async def session_present(
    context: Any, platform: str, page: Any = None, url: str | None = None
) -> bool:
    """Return True once the platform itself proves a signed-in session."""
    if platform == "mastodon":
        return await mastodon_signed_in(page, url or settings.platform_url("mastodon"))
    if platform == "bluesky":
        return await bluesky_signed_in(page)
    cookies = await context.cookies()
    expected = SESSION_COOKIES.get(platform)
    if expected is None:
        # No declared cookie means no way to prove the login: refuse rather
        # than reading any cookie (a guest `did`, a marketing `datr`) as one.
        return False
    return any(
        cookie.get("name") in expected and cookie.get("value") for cookie in cookies
    )


async def connect(
    platform: str,
    *,
    handle: str | None = None,
    provider_factory: ProviderFactory | None = None,
    prompt: Callable[[str], str] | None = None,
    wait_seconds: float = 900.0,
    poll_seconds: float = 2.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Log in once, persist the session and return the connection record."""
    from autonomedia.apis import API_ONLY

    if platform in API_ONLY:
        raise ValueError(
            f"{platform} has no browser sign-in: it posts through its API "
            "(its credentials go in .env; see docs/PLAYBOOK.md)"
        )
    profile_dir = settings.profile_dir(platform)
    profile_dir.mkdir(parents=True, exist_ok=True)
    factory = provider_factory or BrowserProvider
    ask = prompt or input
    if not handle:
        handle = await asyncio.to_thread(ask, f"Your {platform} handle: ")
    handle = (handle or "").strip()
    if not handle:
        raise ValueError("a handle is required to connect a platform")

    deadline = time.monotonic() + wait_seconds
    async with factory(str(profile_dir), task_id=f"connect-{platform}") as context:
        page = context.pages[0] if context.pages else await context.new_page()
        platform_url = CONNECT_URLS.get(platform, settings.platform_url(platform))
        await page.goto(platform_url)
        while not await session_present(context, platform, page, platform_url):
            if time.monotonic() >= deadline:
                raise ConnectTimeoutError(
                    f"{platform}: login not detected within {wait_seconds:.0f}s"
                )
            await asyncio.sleep(poll_seconds)

    session = write_session(profile_dir, handle, now=now)
    status = connection_status(profile_dir, now=now)
    await asyncio.to_thread(
        upsert_connection,
        platform,
        str(profile_dir),
        status=status,
        last_check=session["verified_at"],
    )
    return {
        "platform": platform,
        "handle": handle,
        "profile_path": str(profile_dir),
        "status": status,
        "verified_at": session["verified_at"],
    }


def revoke(platform: str, profile_dir: str | Path | None = None) -> dict[str, Any]:
    """Delete the session and wipe the local profile for one platform.

    ``profile_dir`` overrides the default path so callers that know the
    recorded profile (the web account plane) wipe what they display.
    """
    if profile_dir is None:
        profile_dir = settings.profile_dir(platform)
    target = Path(profile_dir)
    delete_session(target)
    if target.is_dir():
        shutil.rmtree(target)
    upsert_connection(platform, str(target), status=UNINITIALIZED)
    return {
        "platform": platform,
        "status": UNINITIALIZED,
        "profile_path": str(target),
    }


__all__ = [
    "BLUESKY_SUB_KEY",
    "CONNECT_URLS",
    "SESSION_COOKIES",
    "ConnectTimeoutError",
    "bluesky_signed_in",
    "connect",
    "revoke",
    "session_present",
]
