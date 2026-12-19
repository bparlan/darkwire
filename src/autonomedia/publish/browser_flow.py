"""The browser publish: find the composer, type, click once, prove the post."""

import asyncio
import contextlib
import re
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page

from autonomedia.browser.provider import BrowserProvider
from autonomedia.browser.session import read_session
from autonomedia.core import sessions
from autonomedia.core.config import PROJECT_ROOT, settings
from autonomedia.core.platform.base import IdentityMismatch
from autonomedia.core.platform.proof import POST_TIME_SKEW, post_texts
from autonomedia.core.status import (
    FAILED,
    GREEN,
    NEEDS_AUTH,
    NEEDS_REVIEW,
    PUBLISHED,
)
from autonomedia.publish.errors import PublishButtonMissing
from autonomedia.publish.permalinks import is_permalink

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


CONFIRM_TIMEOUT_SECONDS = 20.0


# How long to look for a "Post successful · View post" notice once the
# composer has closed. LinkedIn and X show one, linking the new post.
TOAST_WAIT_SECONDS = 6.0


SCREENSHOT_DIR = PROJECT_ROOT / "storage" / "screenshots"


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


async def _publish_button(page: Page, composer: Any, platform: str) -> Any:
    """Find the composer's own submit control, visible and ready to click.

    The search narrows to the composer's form, then its dialog, then the page,
    so a feed-level "Post" behind a dialog (Threads) is never the one clicked.
    Raises ``PublishButtonMissing`` when nothing appears: nothing was clicked.
    The click itself is the caller's, so it knows exactly when it happened.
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
    return button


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
    page: Page,
    base_url: str,
    handle: str,
    body: str,
    platform: str,
    *,
    not_before: datetime | None = None,
) -> str | None:
    """Read the account timeline for a status whose text is the whole draft.

    Every part of the draft between its links must be in the status (audit
    A9: an older post that only opens the same way is not this one), and a
    status whose ``<time datetime>`` is before ``not_before`` (the click,
    less ``POST_TIME_SKEW``) is an older post.
    """
    username = handle.split("@")[1] if handle.count("@") >= 2 else handle.lstrip("@")
    account_url = f"{base_url.rstrip('/')}/@{username}"
    needles = post_texts(body)
    if not needles:
        return None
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
            text = _plain(await article.inner_text())
            if not all(needle in text for needle in needles):
                continue
            if await _posted_before(article, not_before):
                continue
            anchors = article.locator("a[href]")
            for anchor_index in range(await anchors.count()):
                href = await anchors.nth(anchor_index).get_attribute("href")
                if href and is_permalink(platform, href):
                    if href.startswith("http"):
                        return href
                    return f"{base_url.rstrip('/')}/{href.lstrip('/')}"
    return None


async def _posted_before(article: Any, not_before: datetime | None) -> bool:
    """The article shows a post time, and it is before ``not_before`` (less skew)."""
    if not_before is None:
        return False
    stamps = article.locator("time[datetime]")
    shown: list[datetime] = []
    for index in range(await stamps.count()):
        raw = await stamps.nth(index).get_attribute("datetime") or ""
        try:
            moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        shown.append(moment if moment.tzinfo else moment.replace(tzinfo=UTC))
    return bool(shown) and max(shown) < not_before - POST_TIME_SKEW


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
    page: Page,
    handler: Any,
    body: str,
    profile_dir: str,
    platform: str,
    *,
    clicked_at: datetime | None = None,
) -> dict[str, Any]:
    """Read the permalink (or the profile timeline) and capture evidence.

    ``clicked_at`` is when Publish was clicked: the timeline fallback never
    credits a post shown as older than that.
    """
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
        except PlaywrightError:
            # A navigation is in flight (the execution context was destroyed,
            # or a locator timed out mid-load); poll again once it settles.
            # Any other error is a bug and ends the attempt as needs_review.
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
            page,
            settings.platform_url(platform),
            handle,
            body,
            platform,
            not_before=clicked_at,
        )
    elif handle:
        url = await handler.published_link(page, handle, body, not_before=clicked_at)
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
    handler: Any,
    profile_dir: str,
    content_id: str,
    body: str,
    platform: str,
    *,
    lock_held: bool = False,
) -> dict[str, Any]:
    """Type the draft, click Publish once and prove the post.

    Anything that goes wrong before the click (the browser will not launch,
    the page will not load, a Playwright error while typing or reading back)
    clicked nothing: it ends ``failed`` with "nothing was clicked" and, when a
    page is open, a screenshot (audit B4). Only an error after the click
    escapes, and ``run_publish`` records it as ``needs_review``.
    ``lock_held``: the caller already holds the profile lock (audit A6).
    """
    state = await asyncio.to_thread(sessions.session_state, platform)
    if not sessions.usable(state):
        return {
            "status": NEEDS_AUTH,
            "error": "the platform session is not usable; reconnect the platform",
        }
    handle = (read_session(profile_dir) or {}).get("handle")
    attempt = _Attempt()
    try:
        async with BrowserProvider(
            profile_dir,
            task_id=f"publish-{content_id[:8]}",
            headless=True,
            lock_held=lock_held,
        ) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            try:
                return await _type_click_confirm(
                    page, handler, handle, body, profile_dir, platform, attempt
                )
            except Exception as exc:
                if attempt.clicked_at is not None:
                    raise
                return await _not_clicked(exc, platform, page)
    except Exception as exc:
        if attempt.clicked_at is not None:
            raise
        return await _not_clicked(exc, platform, None)


class _Attempt:
    """When Publish was clicked; ``None`` until the click is sent."""

    clicked_at: datetime | None = None


async def _not_clicked(
    exc: Exception, platform: str, page: Page | None
) -> dict[str, Any]:
    """A browser failure before the click: a plain failure, never a halt."""
    evidence: str | None = None
    if page is not None:
        with contextlib.suppress(Exception):
            evidence = await _screenshot(page, platform, "before_click")
    return {
        "status": FAILED,
        "error": (
            f"the browser failed before the click ({type(exc).__name__}: {exc}); "
            "nothing was clicked"
        ),
        "evidence_path": evidence,
    }


async def _type_click_confirm(
    page: Page,
    handler: Any,
    handle: str | None,
    body: str,
    profile_dir: str,
    platform: str,
    attempt: _Attempt,
) -> dict[str, Any]:
    """Open the composer, type, read back, click once, then confirm."""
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
        state = await asyncio.to_thread(sessions.session_state, platform)
        if state["status"] == GREEN:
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
        button = await _publish_button(page, composer, platform)
    except PublishButtonMissing as exc:
        return {
            "status": FAILED,
            "error": str(exc),
            "observed_text": typed,
            "evidence_path": await _screenshot(page, platform, "no_button"),
        }
    # From here on the post may exist: an error is ambiguous, never "failed".
    attempt.clicked_at = datetime.now(UTC)
    await button.click()
    return await _confirm_publish(
        page, handler, body, profile_dir, platform, clicked_at=attempt.clicked_at
    )
