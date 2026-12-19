"""X (Twitter) platform handler."""

import logging
import re
from datetime import datetime
from typing import Any

from autonomedia.browser.provider import BrowserProvider
from autonomedia.core.config import settings
from autonomedia.core.platform.base import PlatformHandler
from autonomedia.core.platform.proof import absolute, find_post_link

#: Milliseconds to wait for the X composer to show after opening it.
COMPOSER_VISIBLE_TIMEOUT_MS = 20000

logger = logging.getLogger("x_handler")


class XHandler(PlatformHandler):
    """Handler for X (Twitter) posting."""

    CHARACTER_LIMIT = 280
    CHARACTER_LIMITS = {"tweet": 280, "thread": 1000, "reply": 1000}
    FIELD_LIMITS = {
        "hashtags": {"max_count": 3, "max_length": 25},
        "mentions": {"max_count": 1, "max_length": 50},
    }
    COMPOSER_PLACEHOLDERS = ("What is happening?!", "Post text")
    CLASSIC_COMPOSER_SELECTOR = (
        "div[data-testid='tweetTextarea_0'], "
        "div[contenteditable='true'][role='textbox']"
    )

    def __init__(
        self,
        browser_data_dir: str,
        task_id: str | None = None,
    ):
        super().__init__(browser_data_dir, task_id)
        self.x_url = settings.X_URL

    def truncate_tweet(
        self,
        content: str,
        article_link: str | None = None,
        tags: list[str] | None = None,
    ) -> str:
        """Truncate the body while keeping the tag and link envelope intact."""
        suffix = ""
        if tags:
            suffix += " " + " ".join(tags)
        if article_link:
            suffix += f"\n\n{article_link}"
        available_space = self.CHARACTER_LIMIT - len(suffix) - 3

        if len(content) + len(suffix) > self.CHARACTER_LIMIT:
            truncated_content = content[:available_space]
            return truncated_content.rstrip() + "..." + suffix
        return content + suffix

    def preserve_hook(self, content: str) -> str:
        """Preserve the first line as a strong hook."""
        lines = content.split("\n", 1)
        if len(lines) > 1:
            return lines[0] + " " + lines[1]
        return content

    async def published_link(
        self,
        page: Any,
        handle: str,
        body: str,
        *,
        not_before: datetime | None = None,
    ) -> str | None:
        """X stays on the home feed after posting; read the profile instead."""
        base = settings.platform_url("x").rstrip("/")
        user = handle.lstrip("@")
        href = await find_post_link(
            page,
            f"{base}/{user}",
            body,
            rf"/{re.escape(user)}/status/\d+",
            not_before=not_before,
        )
        return absolute(base, href.split("?", 1)[0]) if href else None

    async def find_composer(self, page: Any) -> Any:
        """Return X's inline composer without clicking a submit control."""
        for placeholder in self.COMPOSER_PLACEHOLDERS:
            composer = page.get_by_placeholder(placeholder)
            if await composer.count():
                return composer.first
        classic = page.locator(self.CLASSIC_COMPOSER_SELECTOR)
        if await classic.count():
            return classic.first
        raise ValueError("Compose area not found")

    def format_post(
        self, content: str, tags: list[str], link: str | None = None
    ) -> str:
        """Format the draft as a tweet: hook, hashtags, link, then truncate.

        Args:
            content: The main content of the tweet.
            tags: Hashtags to include, already supplied by the caller.
            link: The URL to append at the end.

        Returns:
            The formatted tweet string, truncated if necessary.
        """
        # 1. Apply hook to content to ensure the first line is prominent.
        processed_content = self.preserve_hook(content)

        # 2. Truncate the body while reserving room for the tag and link
        # envelope, so neither is ever cut in half.
        return self.truncate_tweet(processed_content, link, tags)

    async def compose(
        self, content: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Open X, type the stored draft verbatim into the composer, and stop.

        Formatting happens once in ``render_draft``; this method never re-formats
        or normalizes, so the composer receives exactly the stored draft.
        No send control is located or clicked, so this cannot publish.
        """
        options = options or {}
        text = content

        self.ensure_profile()
        self.log_event(f"Composing on X: {text[:50]}...")

        async with BrowserProvider(
            self.browser_data_dir, task_id=self.task_id
        ) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(self.x_url)
            await self.random_delay(1.0, 2.5)
            composer = page.locator(
                "[data-testid='tweetTextarea_0'], div[contenteditable='true']"
            ).first
            await composer.wait_for(
                state="visible", timeout=COMPOSER_VISIBLE_TIMEOUT_MS
            )
            await self.random_delay(0.4, 1.2)
            await self.type_like_human(composer, text)
            evidence = await self.capture_compose_evidence(
                composer, page, text=text, options=options
            )
            self.log_event(
                "Draft typed; no submit performed "
                f"(matches={evidence['text_matches']}, "
                f"evidence={evidence['evidence_path']})"
            )

        return {
            "status": "composed",
            "content": text,
            "platform": "x",
            "character_count": len(text),
            **evidence,
        }
