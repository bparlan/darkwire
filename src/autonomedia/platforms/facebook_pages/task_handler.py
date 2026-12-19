"""Facebook Pages composer handler.

A Page is posted to from the Page itself, acting *as* the Page. The home feed
(facebook.com) is the personal profile's ("What's on your mind, <name>?"), so
composing there would post to the personal timeline. Read Dec 2026: on the
Page, a profile acting as the person sees **Switch Now**; only after switching
does the Page's composer post as the Page. This handler goes to the Page and
refuses to type while that switch is still offered.
"""

import re
from datetime import datetime
from typing import Any

from autonomedia.browser.provider import BrowserProvider
from autonomedia.browser.session import read_session
from autonomedia.core.config import settings
from autonomedia.core.platform.base import IdentityMismatch, PlatformHandler
from autonomedia.core.platform.proof import absolute, find_post_link_hovering

SWITCH_TO_PAGE = re.compile(r"^Switch now$", re.IGNORECASE)
OPEN_COMPOSER = re.compile(
    r"^(What's on your mind|Create post|Write something)", re.IGNORECASE
)
POST_LINK = (
    r"/(?:[^/?#]+/posts/(?:\d+|pfbid[0-9A-Za-z]+)"
    r"|permalink\.php\?story_fbid=[^&#]+)"
)


class FacebookPagesHandler(PlatformHandler):
    """Type a stored draft into a Page composer; publish stays in ``publish``."""

    PLATFORM = "facebook_pages"
    CHARACTER_LIMITS = {"post": 63_206, "link": 63_206}
    FIELD_LIMITS = {
        "tags": {"max_count": 5, "max_length": 50},
        "description": {"max_length": 63_206},
    }
    LIMIT = 63_206
    COMPOSER_PLACEHOLDERS = (
        "What's on your mind",
        "Write something",
        "Create post",
    )
    CLASSIC_COMPOSER_SELECTOR = (
        "div[role='dialog'] div[contenteditable='true'][role='textbox']"
    )
    COMPOSER_WAIT_MS = 10_000

    def start_url(self, handle: str | None) -> str:
        """The Page itself; the home feed belongs to the personal profile."""
        if handle and re.match(r"^https?://", handle):
            return handle  # the Page URL recorded at connect
        return settings.platform_url("facebook_pages")

    def format_post(
        self, content: str, tags: list[str], link: str | None = None
    ) -> str:
        """Render one post: body, tags, then the link, as blank-line paragraphs.

        The body keeps its own line breaks and is cut, ending in ``...``, only
        when the whole post would exceed ``LIMIT`` characters.
        """
        body = content.strip()
        parts = [body]
        if tags:
            parts.append(" ".join(tags))
        if link:
            parts.append(link.strip())
        suffix = "\n\n".join(part for part in parts[1:] if part)
        suffix = f"\n\n{suffix}" if suffix else ""
        if len(body) + len(suffix) <= self.LIMIT:
            return body + suffix
        room = max(0, self.LIMIT - len(suffix) - 3)
        return body[:room].rstrip() + "..." + suffix

    async def find_composer(self, page: Any) -> Any:
        """The Page's post dialog editor, only while acting as the Page."""
        if await page.get_by_role("button", name=SWITCH_TO_PAGE).count():
            raise IdentityMismatch(
                "this browser profile is acting as your personal account, not "
                "the Page (Switch Now is offered). On Platforms press Connect "
                "for Facebook Pages, open your Page in that window, press "
                "Switch Now, close it, then retry"
            )
        editor = page.locator(self.CLASSIC_COMPOSER_SELECTOR)
        if await editor.count():
            return editor.first
        trigger = page.get_by_role("button", name=OPEN_COMPOSER).first
        if await trigger.count():
            await trigger.click()  # opens the post dialog; never a submit
            try:
                await editor.first.wait_for(
                    state="visible", timeout=self.COMPOSER_WAIT_MS
                )
            except Exception as exc:  # noqa: BLE001 - reported below
                raise ValueError("Compose area not found") from exc
            return editor.first
        raise ValueError("Compose area not found")

    async def published_link(
        self,
        page: Any,
        handle: str,
        body: str,
        *,
        not_before: datetime | None = None,
    ) -> str | None:
        """Find the new post on the Page by its opening text; return its URL.

        The query string is dropped unless the link is a ``permalink.php`` one,
        whose ids live in it. The Page shows no machine-readable post time,
        so ``not_before`` cannot be checked here; the whole text still must
        match.
        """
        page_url = self.start_url(handle)
        # A post's timestamp is its permalink, filled in only on hover, and
        # the Page's newest posts sit below its header: scroll, then hover.
        href = await find_post_link_hovering(page, page_url, body, POST_LINK)
        if not href:
            return None
        if "permalink.php" not in href:
            href = href.split("?", 1)[0]
        return absolute("https://www.facebook.com", href)

    async def compose(
        self, content: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Type the stored draft verbatim into the Page's composer; never submit.

        Returns:
            ``status``, ``content``, ``platform``, ``character_count`` and the
            evidence from ``capture_compose_evidence``.

        Raises:
            ProfileMissing: The platform profile was never logged in.
            IdentityMismatch: The profile is acting as the person, not the Page.
            ValueError: No composer could be found.
        """
        options = options or {}
        self.ensure_profile()
        self.log_event(f"Composing on Facebook Page: {content[:50]}...")
        async with BrowserProvider(
            self.browser_data_dir, task_id=self.task_id
        ) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            handle = (read_session(self.browser_data_dir) or {}).get("handle")
            await page.goto(self.start_url(handle))
            await self.random_delay(1.0, 3.0)
            composer = await self.find_composer(page)
            await self.type_like_human(composer, content)
            evidence = await self.capture_compose_evidence(
                composer, page, text=content, options=options
            )
            self.log_event(
                "Draft typed; no submit performed "
                f"(matches={evidence['text_matches']}, "
                f"evidence={evidence['evidence_path']})"
            )
        return {
            "status": "composed",
            "content": content,
            "platform": "facebook_pages",
            "character_count": len(content),
            **evidence,
        }
