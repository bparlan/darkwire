"""Publish one approved content row onto its platform.

The transaction is deliberately boring:

1. ``check_publish_ready`` validates the manual gates with no side effects:
   approval, all three pause scopes, session, platform cap, platform/global
   gap, link window and a short per-content rate limit. The repeat interval is
   the scheduler's gate; a manual publish may run early.
2. ``claim_content_for_publish`` appends the ``attempting`` row atomically.
   The partial unique index allows exactly one in-flight attempt per content.
3. Playwright types the stored body, clicks Publish exactly once, and looks for
   a permalink; a missing permalink triggers the timeline fallback. A platform
   switched to its official API (``autonomedia.apis``) posts with one API call
   instead and reads the post back.
4. ``finish_publish_attempt`` records evidence and the outcome. Repeats append
   published rows; the idea and content stay approved.
"""

import asyncio
import logging
import re
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import Page

from autonomedia import apis
from autonomedia.browser.provider import BrowserProvider
from autonomedia.browser.session import read_session
from autonomedia.content.brands import UNRESOLVED_CLOSE, UNRESOLVED_MARKER
from autonomedia.content.mentions import stray_mentions
from autonomedia.core import sessions
from autonomedia.core.config import PROJECT_ROOT, settings
from autonomedia.core.database import (
    AttemptNotLinkable,
    claim_content_for_publish,
    finish_publish_attempt,
    get_content,
    get_idea,
    get_post_history,
    record_publish_link,
)
from autonomedia.core.platform import get_handler
from autonomedia.core.platform.base import IdentityMismatch
from autonomedia.core.status import (
    FAILED,
    GREEN,
    NEEDS_AUTH,
    NEEDS_REVIEW,
    PUBLISHED,
)
from autonomedia.scheduler import SPENT_REASON, WINDOW_REASON, schedule_view

logger = logging.getLogger("publish")

# Every registered handler has a composer and a publish path. The per-platform
# ``PUBLISH_PLATFORMS`` allowlist still decides which may run; it defaults to
# ``mastodon`` until the operator verifies a real post on another platform.
PUBLISHABLE_PLATFORMS = frozenset(
    {
        "mastodon",
        "linkedin",
        "x",
        "bluesky",
        "threads",
        "facebook_pages",
        "farcaster",
        "nostr",
        "lens",
    }
)
PUBLISH_BUTTON = re.compile(r"^(Publish|Post|Toot)$", re.IGNORECASE)
# Submit controls that are not a button named as above (read from the live
# sites). Submit selectors live only here, never in a platform module.
PUBLISH_BUTTON_SELECTORS = {
    # aria-label "Publish post" inside the New post dialog (bsky.app, Dec 2026).
    "bluesky": "[data-testid='composerPublishBtn']",
    # The inline composer's "Post"; "Schedule post" sits next to it (x.com).
    "x": "[data-testid='tweetButtonInline']",
}
# A two-step post dialog (Facebook Pages) asks for "Next" before "Post".
NEXT_BUTTON = re.compile(r"^Next$", re.IGNORECASE)


class PublishButtonMissing(RuntimeError):
    """No submit control appeared: nothing was clicked."""


# Each platform exposes its permalink in a different URL shape.
PERMALINKS = {
    # /@user/123, /@user@host/123 (Mastodon 4.6 UI) and /web/@user/123.
    "mastodon": re.compile(r"/(?:web/)?@[^/]+/(\d+)(?:$|[?#])"),
    # /user/status/123 (x.com and twitter.com).
    "x": re.compile(r"/[^/]+/status/(\d+)(?:$|[?#])"),
    # /profile/<handle>/post/<rkey>.
    "bluesky": re.compile(r"/profile/[^/]+/post/[A-Za-z0-9]+(?:$|[?#])"),
    # /@user/post/<shortcode>.
    "threads": re.compile(r"/@[^/]+/post/[A-Za-z0-9_-]+(?:$|[?#])"),
    # /feed/update/urn:li:(share|ugcPost|activity):<id>[/].
    "linkedin": re.compile(
        r"/feed/update/urn:li:(?:share|ugcPost|activity):\d+/?(?:$|[?#])"
    ),
    # /<page>/posts/<id|pfbid…> or /permalink.php?story_fbid=<id>.
    "facebook_pages": re.compile(
        r"/(?:posts/(?:\d+|pfbid[0-9A-Za-z]+)|permalink\.php\?story_fbid=\w+)"
        r"(?:$|[?#&/])"
    ),
}


def is_permalink(platform: str, url: str) -> bool:
    """Return True when ``url`` is a published-post URL for ``platform``."""
    pattern = PERMALINKS.get(platform)
    return bool(pattern and pattern.search(url))


def _site_host(platform: str) -> str:
    host = urlsplit(settings.platform_url(platform)).hostname or ""
    return host.removeprefix("www.")


def record_link(content_id: str, attempt_id: int, url: str) -> dict[str, Any]:
    """Give an attempt the real link of its post, checked against the platform.

    The link must be a post permalink on the platform's own site; anything
    else is refused (``PublishInvalid``, 422) before the database changes; an
    attempt that clicked nothing is refused with ``PublishConflict`` (409).
    """
    content = get_content(content_id)
    if content is None:
        raise PublishNotFound(f"content {content_id} not found")
    platform = content["platform"]
    link = (url or "").strip()
    parts = urlsplit(link)
    site = _site_host(platform)
    host = (parts.hostname or "").removeprefix("www.")
    if parts.scheme not in ("http", "https") or not (
        host == site or host.endswith(f".{site}")
    ):
        raise PublishInvalid(f"that is not a {platform} link (expected {site})")
    if not is_permalink(platform, link):
        raise PublishInvalid(
            f"that is not a link to one {platform} post; open the post itself "
            "and copy its address"
        )
    try:
        return record_publish_link(content_id, attempt_id, link)
    except AttemptNotLinkable as exc:
        raise PublishConflict(str(exc)) from exc


CONFIRM_TIMEOUT_SECONDS = 20.0
# How long to look for a "Post successful · View post" notice once the
# composer has closed. LinkedIn and X show one, linking the new post.
TOAST_WAIT_SECONDS = 6.0
SCREENSHOT_DIR = PROJECT_ROOT / "storage" / "screenshots"


class PublishError(RuntimeError):
    """A publish request the API should refuse with a 4xx."""

    status_code = 409


class PublishDisabled(PublishError):
    status_code = 409


class PublishNotFound(PublishError):
    status_code = 404


class PublishInvalid(PublishError):
    status_code = 422


class PublishConflict(PublishError):
    status_code = 409


class PublishRateLimited(PublishError):
    status_code = 429


def _age_seconds(stamp: Any) -> float | None:
    """Seconds since a SQLite/ISO timestamp; ``None`` when unparseable."""
    if not stamp:
        return None
    text = str(stamp).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return (datetime.now(UTC) - moment).total_seconds()


def _ignore_manual_blocks(block: str) -> bool:
    """Halts (global or per platform) and the repeat interval are the loop's.

    An explicit operator publish is the operator's own call over them.
    """
    return block.startswith(("halted:", "platform halted:")) or block in (
        "repeat not due",
        "first post not confirmed",  # a manual publish is how the first one happens
        SPENT_REASON,  # the already-published check below names the CLI override
        WINDOW_REASON,  # windows pace the loop; an operator posts when they choose
    )


def check_publish_ready(
    content_id: str, *, repost: bool = False
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate every manual gate with no side effects.

    Returns the approved content and its idea. The scheduler's halt does not
    stop an explicit operator publish; it only stops the loop.

    A content that already has a published attempt is refused unless
    ``repost`` is set: a repeat is a fresh rewrite (D3), so posting the same
    row twice is a stray click, not a plan. The override is CLI-only
    (``autonomedia-ideas publish --repost``).
    """
    if not settings.publish_enabled:
        raise PublishDisabled("publishing is disabled (PUBLISH_ENABLED=false)")
    content = get_content(content_id)
    if content is None:
        raise PublishNotFound(f"content {content_id} not found")
    platform = content["platform"]
    if platform not in PUBLISHABLE_PLATFORMS:
        raise PublishConflict(f"publishing is not implemented for {platform}")
    if platform not in settings.publishable_platforms:
        raise PublishConflict(
            f"{platform} is disabled in PUBLISH_PLATFORMS; "
            "verify one real post before enabling it"
        )
    idea = get_idea(content["idea_id"])
    if idea is None:
        raise PublishNotFound(f"idea {content['idea_id']} not found")
    if not content.get("approved_at"):
        raise PublishConflict("content is not approved; approve it on the rail first")
    if content.get("paused_at"):
        raise PublishConflict("content is paused; resume it first")
    if idea.get("paused_at"):
        raise PublishConflict("idea is paused; resume it first")
    body = content.get("body") or ""
    if not body.strip():
        raise PublishConflict("stored draft is empty")
    if UNRESOLVED_MARKER in body:
        key = body.split(UNRESOLVED_MARKER, 1)[1].split(UNRESOLVED_CLOSE, 1)[0]
        raise PublishConflict(
            f"{platform} draft still contains an unresolved brand token "
            f"{UNRESOLVED_MARKER}{key}{UNRESOLVED_CLOSE}; "
            "fix the handle and re-render"
        )
    strays = stray_mentions(body, platform)
    if strays:
        raise PublishConflict(
            f"{platform} draft tags accounts that are not in the Brand Ledger "
            f"for {platform}: {', '.join(strays)}; redraft it"
        )
    state = sessions.session_state(platform)
    if not sessions.usable(state):
        raise PublishConflict(
            f"session is {state['status']} ({state['reason']}); "
            "connect the platform first"
        )

    view = schedule_view()
    row = next(
        (item for item in view["rows"] if item["content_id"] == content_id), None
    )
    if row is not None:
        blocks = [b for b in row["blocks"] if not _ignore_manual_blocks(b)]
        if blocks:
            reason = blocks[0]
            if "cap" in reason or "gap" in reason:
                raise PublishRateLimited(reason)
            raise PublishConflict(reason)

    history = [
        entry
        for entry in get_post_history(content["idea_id"])
        if entry.get("content_id") == content_id
    ]
    published = [entry for entry in history if entry["status"] == PUBLISHED]
    if published and not repost:
        link = published[0].get("published_url") or "no link recorded"
        raise PublishConflict(
            f"already published on {platform} ({link}); a repeat needs a fresh "
            "rewrite. To post this same text again on purpose, run "
            f"autonomedia-ideas publish --repost {content_id}"
        )
    if published:
        elapsed = _age_seconds(published[0].get("last_posted_at"))
        interval = settings.publish_min_interval_seconds
        if elapsed is not None and elapsed < interval:
            remaining = int(interval - elapsed) + 1
            raise PublishRateLimited(
                f"rate limited; retry in {remaining}s "
                f"(PUBLISH_MIN_INTERVAL_SECONDS={interval:g})"
            )
    return content, idea


def _screenshot_path(platform: str, kind: str) -> Path:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    return SCREENSHOT_DIR / f"{uuid.uuid4().hex}_{platform}_publish_{kind}.png"


async def _screenshot(page: Page, platform: str, kind: str = "evidence") -> str:
    path = _screenshot_path(platform, kind)
    await page.screenshot(path=str(path))
    return str(path)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


async def _composer_present(page: Page, handler: Any) -> bool:
    """The composer is still on screen (and therefore the click did not land)."""
    for placeholder in handler.COMPOSER_PLACEHOLDERS:
        if await page.get_by_placeholder(placeholder).count():
            return True
    return await page.locator(handler.CLASSIC_COMPOSER_SELECTOR).count() > 0


async def _click_publish(page: Page, composer: Any, platform: str) -> None:
    """Find the composer's own submit control and click it once.

    The search narrows to the composer's form, then its dialog, then the page,
    so a feed-level "Post" behind a dialog (Threads) is never the one clicked.
    Raises ``PublishButtonMissing`` when nothing appears: nothing was clicked.
    """
    selector = PUBLISH_BUTTON_SELECTORS.get(platform)
    if selector:
        button = page.locator(selector).first
    else:
        button = await _scoped_button(page, composer, PUBLISH_BUTTON)
        if button is None:
            step = await _scoped_button(page, composer, NEXT_BUTTON)
            if step is not None:
                await step.click()
                await page.wait_for_timeout(1_500)
                button = await _scoped_button(page, composer, PUBLISH_BUTTON)
    if button is None:
        raise PublishButtonMissing("publish button not found; nothing was clicked")
    try:
        await button.wait_for(state="visible", timeout=10_000)
    except Exception as exc:  # noqa: BLE001 - mapped to a plain failure
        raise PublishButtonMissing(
            "publish button never became visible; nothing was clicked"
        ) from exc
    await button.click()


async def _scoped_button(page: Page, composer: Any, name: re.Pattern[str]) -> Any:
    for scope in (
        composer.locator("xpath=ancestor::form[1]"),
        composer.locator("xpath=ancestor::*[@role='dialog'][1]"),
    ):
        try:
            if not await scope.count():
                continue
        except Exception:  # noqa: BLE001 - detached composer: try the next scope
            continue
        button = scope.get_by_role("button", name=name).first
        if await button.count():
            return button
    button = page.get_by_role("button", name=name).first
    return button if await button.count() else None


async def _status_from_profile(
    page: Page, base_url: str, handle: str, body: str, platform: str
) -> str | None:
    """Read the account timeline for a status whose text starts with the draft."""
    username = handle.split("@")[1] if handle.count("@") >= 2 else handle.lstrip("@")
    account_url = f"{base_url.rstrip('/')}/@{username}"
    needle = _plain(body)[:80]
    for attempt in range(6):
        if attempt:
            await page.wait_for_timeout(2_500)
        try:
            await page.goto(account_url)
        except Exception:
            continue
        await page.wait_for_timeout(1_500)
        articles = page.locator("article")
        for index in range(min(await articles.count(), 10)):
            article = articles.nth(index)
            if needle not in _plain(await article.inner_text()):
                continue
            anchors = article.locator("a[href]")
            for anchor_index in range(await anchors.count()):
                href = await anchors.nth(anchor_index).get_attribute("href")
                if href and is_permalink(platform, href):
                    if href.startswith("http"):
                        return href
                    return f"{base_url.rstrip('/')}/{href.lstrip('/')}"
    return None


# The link a site puts in its "posted" notice, named View / View post. Only
# links that are this platform's permalinks count; a feed's own post links are
# named by their timestamps, not like this.
TOAST_LINKS_JS = r"""() => {
  const named = /^\s*(view|view post|see post|see your post)\s*$/i;
  return [...document.querySelectorAll('a[href]')]
    .filter((a) => named.test(a.innerText || '')
      || named.test(a.getAttribute('aria-label') || ''))
    .map((a) => a.href);
}"""


async def _toast_permalink(page: Page, platform: str) -> str | None:
    """The new post's link from the site's own "posted" notice, if one shows."""
    try:
        hrefs = await page.evaluate(TOAST_LINKS_JS)
    except Exception:  # noqa: BLE001 - mid-navigation: no notice to read
        return None
    for href in hrefs or []:
        if is_permalink(platform, str(href)):
            return str(href)
    return None


async def _confirm_publish(
    page: Page, handler: Any, body: str, profile_dir: str, platform: str
) -> dict[str, Any]:
    """Read the permalink (or the profile timeline) and capture evidence."""
    deadline = time.monotonic() + CONFIRM_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if is_permalink(platform, page.url):
            await page.wait_for_timeout(800)
            article = page.locator("article").first
            observed = (
                (await article.inner_text()).strip() if await article.count() else None
            )
            return {
                "status": PUBLISHED,
                "url": page.url,
                "observed_text": observed,
                "evidence_path": await _screenshot(page, platform),
            }
        try:
            present = await _composer_present(page, handler)
        except Exception:
            # A navigation is in flight; poll again once it settles.
            present = True
        if not present:
            break
        await asyncio.sleep(0.5)

    # The site's own notice names the new post exactly; a page scan later can
    # only infer it (and a post without a link yet can't be found there).
    toast_deadline = time.monotonic() + TOAST_WAIT_SECONDS
    while time.monotonic() < toast_deadline:
        toast = await _toast_permalink(page, platform)
        if toast:
            return {
                "status": PUBLISHED,
                "url": toast,
                "observed_text": None,
                "evidence_path": await _screenshot(page, platform),
            }
        await asyncio.sleep(0.5)

    session = read_session(profile_dir) or {}
    handle = session.get("handle")
    # No permalink after the click: look for the new post where the platform
    # lists the account's posts (Mastodon's timeline here; other platforms
    # through their handler's ``published_link``). Nothing found means review,
    # never a guess.
    url: str | None = None
    if handle and platform == "mastodon":
        url = await _status_from_profile(
            page, settings.platform_url(platform), handle, body, platform
        )
    elif handle:
        url = await handler.published_link(page, handle, body)
    if url:
        observed = None
        article = page.locator("article").first
        if await article.count():
            observed = (await article.inner_text()).strip()
        return {
            "status": PUBLISHED,
            "url": url,
            "observed_text": observed,
            "evidence_path": await _screenshot(page, platform),
        }

    return {
        "status": NEEDS_REVIEW,
        "error": (
            "Publish was clicked but neither a status permalink nor a matching "
            "timeline entry was observed"
        ),
        "evidence_path": await _screenshot(page, platform, "ambiguous"),
    }


async def _publish_one(
    handler: Any, profile_dir: str, content_id: str, body: str, platform: str
) -> dict[str, Any]:
    if not sessions.usable(sessions.session_state(platform)):
        return {
            "status": NEEDS_AUTH,
            "error": "the platform session is not usable; reconnect the platform",
        }
    handle = (read_session(profile_dir) or {}).get("handle")
    async with BrowserProvider(
        profile_dir, task_id=f"publish-{content_id[:8]}", headless=True
    ) as context:
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(handler.start_url(handle))
        await page.wait_for_timeout(1_500)
        try:
            composer = await handler.find_composer(page)
        except IdentityMismatch as exc:
            # Signed in as the wrong identity (a person, not the Page).
            return {
                "status": NEEDS_AUTH,
                "error": str(exc),
                "evidence_path": await _screenshot(page, platform, "identity"),
            }
        except ValueError:
            evidence = await _screenshot(page, platform, "no_composer")
            if sessions.session_state(platform)["status"] == GREEN:
                # Verified live moments ago: the page changed, not the login.
                # Nothing was clicked, so this is a plain failure, not a halt.
                return {
                    "status": FAILED,
                    "error": (
                        "composer not found although the session is live; "
                        "the page layout has probably changed"
                    ),
                    "evidence_path": evidence,
                }
            return {
                "status": NEEDS_AUTH,
                "error": "composer not found; the profile is probably signed out",
                "evidence_path": evidence,
            }

        await handler.type_like_human(composer, body)
        typed = (await handler.read_composer_text(composer)).strip()
        # Rich editors render paragraphs their own way; compare the words, as
        # the composer check does. Any real difference stops before the click.
        if _plain(typed) != _plain(body):
            return {
                "status": FAILED,
                "error": "composer read-back does not match the stored draft; "
                "nothing was clicked",
                "observed_text": typed,
                "evidence_path": await _screenshot(page, platform, "readback"),
            }

        try:
            await _click_publish(page, composer, platform)
        except PublishButtonMissing as exc:
            return {
                "status": FAILED,
                "error": str(exc),
                "observed_text": typed,
                "evidence_path": await _screenshot(page, platform, "no_button"),
            }
        return await _confirm_publish(page, handler, body, profile_dir, platform)


async def run_publish(
    content_id: str, trigger: str = "manual", *, repost: bool = False
) -> dict[str, Any]:
    """Run one publish attempt for one content row and return its outcome.

    A published variant is spent (D3): every trigger is refused unless the
    operator forces a repost from the CLI.
    """
    try:
        content, _idea = check_publish_ready(content_id, repost=repost)
    except PublishError as exc:
        logger.warning(f"Publish rejected for {content_id}: {exc}")
        return {
            "outcome": "rejected",
            "content_id": content_id,
            "error": str(exc),
        }

    platform = content["platform"]
    # Check the session before claiming: a refusal here clicks nothing, so it
    # records the session as expired (blocking the queue) without a halt.
    state = await sessions.ensure_live(platform)
    if not sessions.usable(state):
        logger.warning(f"Publish rejected for {content_id}: {state['reason']}")
        return {
            "outcome": "rejected",
            "content_id": content_id,
            "platform": platform,
            "error": f"{state['reason']}; reconnect {platform}",
        }
    attempt_id = claim_content_for_publish(content_id)
    if attempt_id is None:
        logger.warning(f"Publish skipped for {content_id}: claim lost")
        return {
            "outcome": "skipped",
            "content_id": content_id,
            "platform": platform,
            "error": "content is not approved, is paused, or is already in flight",
        }

    profile_dir = str(settings.profile_dir(platform))
    logger.info(
        f"Publishing content {content_id} on {platform} (attempt {attempt_id}, "
        f"trigger={trigger})"
    )
    started = time.monotonic()
    try:
        if apis.uses_api(platform):
            # Official API: the key makes a repeated request a no-op (Mastodon).
            result = await apis.publish(
                platform, content["body"], f"darkwire-{content_id}-{attempt_id}"
            )
        else:
            handler = get_handler(
                platform, profile_dir, task_id=f"publish-{content_id[:8]}"
            )
            result = await _publish_one(
                handler, profile_dir, content_id, content["body"], platform
            )
    except Exception as exc:  # noqa: BLE001 - recorded, not hidden
        logger.exception(f"Publish attempt {attempt_id} crashed")
        result = {
            "status": NEEDS_REVIEW,
            "error": f"{type(exc).__name__}: {exc}",
        }

    duration = time.monotonic() - started
    finish_publish_attempt(
        attempt_id,
        content_id,
        result["status"],
        url=result.get("url"),
        observed_text=result.get("observed_text"),
        evidence_path=result.get("evidence_path"),
        error=result.get("error"),
        external_id=result.get("external_id"),
    )
    logger.info(
        f"Content {content_id} on {platform}: {result['status']} "
        f"in {duration:.1f}s (evidence={result.get('evidence_path')})"
    )
    return {
        "outcome": result["status"],
        "content_id": content_id,
        "platform": platform,
        "attempt_id": attempt_id,
        "duration_seconds": round(duration, 1),
        "url": result.get("url"),
        "observed_text": result.get("observed_text"),
        "evidence_path": result.get("evidence_path"),
        "error": result.get("error"),
    }
