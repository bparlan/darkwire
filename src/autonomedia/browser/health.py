"""Read-only liveness probes for the connected platform profiles.

A cookie in a profile proves a login happened once; it does not prove the
platform still accepts it. ``connection_status`` reads the local clock, so a
revoked or expired session keeps a green dot for up to a day. These probes ask
the platform itself, over the profile's own cookies, on an endpoint a guest is
redirected away from, so an expired session is reported instead of a stale
green.

The probes are GETs only: nothing is typed, clicked or posted, and a failed
probe never edits the profile, the session file or the database. Platforms
without a session are reported without launching a browser at all.
"""

import asyncio
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from autonomedia.browser.connect import session_present
from autonomedia.browser.provider import BrowserProvider
from autonomedia.browser.session import read_session
from autonomedia.core.config import CONNECTABLE_PLATFORMS, settings

ProviderFactory = Callable[..., Any]

# Where each platform proves the session, appended to its configured base URL.
# Every endpoint below is authenticated-only, so a redirect out of it means the
# cookies were not accepted.
HTTP_PROBES: dict[str, str] = {
    "mastodon": "/deck/",
    "linkedin": "/feed/",
    "threads": "/settings",
    "facebook_pages": "/bookmarks",
    "x": "/home",
}

# Fragments that mark a redirect as "the platform refused these cookies".
LOGIN_MARKERS = (
    "login",
    "signin",
    "sign-in",
    "sign_in",
    "auth",
    "challenge",
    "checkpoint",
    "next=",
)

# The page-based platforms: Bluesky keeps its OAuth session in IndexedDB, so
# its shell is the only proof; x.com answers 403 to headless requests whatever
# the cookies are (bot wall), so its shell decides instead of its HTTP status.
DOM_PLATFORMS = frozenset({"bluesky", "x", "facebook_pages"})

X_SIGNED_IN_SELECTOR = '[data-testid="SideNav_AccountSwitcher_Button"]'
X_SHELL_JS = (
    "() => {"
    f" if (document.querySelector({X_SIGNED_IN_SELECTOR!r})) return 'signed_in';"
    " const href = location.href;"
    " if (href.includes('/login') || href.includes('/i/flow/login'))"
    " return 'guest';"
    " const text = document.body ? document.body.innerText : '';"
    " if (text.includes('Continue with phone')) return 'guest';"
    " return 'unknown';"
    "}"
)

# Facebook answers a direct request for an authenticated page with HTTP 400
# (Dec 2026), so its shell decides: the account menu means signed in, the
# login form means signed out. The HTTP probe stays as the fallback.
FACEBOOK_SHELL_JS = (
    "() => {"
    ' if (document.querySelector(\'[aria-label="Account, your profile"],'
    " [aria-label=\"Your profile\"]')) return 'signed_in';"
    " if (document.querySelector('input[name=\"email\"]')"
    " && document.querySelector('input[name=\"pass\"]')) return 'guest';"
    " if (location.href.includes('/login')) return 'guest';"
    " return 'unknown';"
    "}"
)
SHELL_JS = {"x": X_SHELL_JS, "facebook_pages": FACEBOOK_SHELL_JS}

PROBE_TIMEOUT_MS = 15_000
DOM_TIMEOUT = 15.0
DOM_POLL = 0.5


def _http_verdict(status: int, location: str | None) -> tuple[bool | None, str]:
    """Map one probe response to (live, reason); ``None`` means inconclusive."""
    if 200 <= status < 300:
        return True, f"HTTP {status}"
    if 300 <= status < 400:
        if any(marker in (location or "").lower() for marker in LOGIN_MARKERS):
            return False, f"login redirect: {location}"
        return None, f"unexpected redirect: {location}"
    if status in (401, 403, 999):
        return None, f"probe blocked (HTTP {status})"
    return None, f"unexpected HTTP {status}"


async def _http_probe(
    context: Any, platform: str, base_url: str
) -> tuple[bool | None, str]:
    """Read the platform's authenticated endpoint with the profile's cookies."""
    url = base_url.rstrip("/") + HTTP_PROBES[platform]
    try:
        response = await context.request.get(
            url, max_redirects=0, timeout=PROBE_TIMEOUT_MS
        )
    except Exception as exc:  # noqa: BLE001 - a dead profile or a dead network
        return None, f"request failed: {type(exc).__name__}"
    return _http_verdict(int(response.status), response.headers.get("location"))


async def _shell_state(context: Any, platform: str, page: Any, url: str) -> bool | None:
    """Read the rendered shell: True signed in, False guest, None still loading."""
    if platform == "bluesky":
        return True if await session_present(context, platform, page, url) else None
    try:
        state = await page.evaluate(SHELL_JS[platform])
    except Exception:  # noqa: BLE001 - the page may be mid-redirect
        return None
    if state == "signed_in":
        return True
    if state == "guest":
        return False
    return None


async def _dom_probe(
    context: Any,
    platform: str,
    base_url: str,
    *,
    budget: float,
    poll: float,
) -> tuple[bool | None, str]:
    """Load the platform's home and read the shell until it settles."""
    page = await context.new_page()
    try:
        await page.goto(
            base_url, wait_until="domcontentloaded", timeout=PROBE_TIMEOUT_MS
        )
    except Exception as exc:  # noqa: BLE001 - navigation is the probe itself
        return None, f"page load failed: {type(exc).__name__}"
    deadline = time.monotonic() + budget
    while True:
        state = await _shell_state(context, platform, page, base_url)
        if state is True:
            return True, "signed-in shell"
        if state is False:
            return False, "signed-out shell"
        if time.monotonic() >= deadline:
            # A shell that never settled proves nothing either way (a slow
            # page, a stalled script): inconclusive, so the session is probed
            # again instead of being stored as expired (audit B14).
            if platform in HTTP_PROBES:
                return None, f"shell unclear after {budget:.0f}s"
            return None, f"signed-in shell not detected within {budget:.0f}s"
        await asyncio.sleep(poll)


async def check_platform(
    platform: str,
    *,
    profile_dir: str | Path | None = None,
    provider_factory: ProviderFactory | None = None,
    dom_timeout: float = DOM_TIMEOUT,
    poll: float = DOM_POLL,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Probe one platform's profile and return its verdict without side effects."""
    path = (
        Path(profile_dir) if profile_dir is not None else settings.profile_dir(platform)
    )
    result: dict[str, Any] = {
        "platform": platform,
        "profile_path": str(path),
        "checked_at": (now or datetime.now(UTC)).isoformat(),
        "live": None,
        "reason": "",
    }
    if read_session(path) is None:
        result["reason"] = "no session - connect first"
        return result
    base_url = settings.platform_url(platform)
    factory = provider_factory or BrowserProvider
    try:
        async with factory(
            str(path), task_id=f"health-{platform}", headless=True
        ) as context:
            if platform in DOM_PLATFORMS:
                live, reason = await _dom_probe(
                    context, platform, base_url, budget=dom_timeout, poll=poll
                )
                if live is None and platform in HTTP_PROBES:
                    live, reason = await _http_probe(context, platform, base_url)
            else:
                live, reason = await _http_probe(context, platform, base_url)
    except Exception as exc:  # noqa: BLE001 - the browser itself may fail to start
        result["reason"] = f"probe failed: {type(exc).__name__}: {exc}"
        return result
    result["live"] = live
    result["reason"] = reason
    return result


async def check_all(
    *,
    platforms: Iterable[str] | None = None,
    provider_factory: ProviderFactory | None = None,
    concurrency: int = 4,
    dom_timeout: float = DOM_TIMEOUT,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Probe every connected platform in parallel and return the verdicts."""
    wanted = [
        platform
        for platform in (platforms or CONNECTABLE_PLATFORMS)
        if platform in CONNECTABLE_PLATFORMS
    ]
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def one(platform: str) -> dict[str, Any]:
        async with semaphore:
            return await check_platform(
                platform,
                provider_factory=provider_factory,
                dom_timeout=dom_timeout,
                now=now,
            )

    return list(await asyncio.gather(*(one(platform) for platform in wanted)))
