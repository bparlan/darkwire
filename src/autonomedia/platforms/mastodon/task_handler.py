"""Mastodon platform handler."""

import logging
import re
from typing import Any

from autonomedia.browser.provider import BrowserProvider
from autonomedia.core.config import settings
from autonomedia.core.platform.base import PlatformHandler

logger = logging.getLogger("mastodon_adapter")


class MastodonHandler(PlatformHandler):
    """Handler for Mastodon posting."""

    CHARACTER_LIMITS = {"toot": 500, "status": 500, "note": 500}
    FIELD_LIMITS = {
        "tags": {"max_count": 5, "max_length": 25},
        "emojis": {"max_count": 4, "max_length": 20},
    }

    def __init__(
        self,
        browser_data_dir: str,
        task_id: str | None = None,
    ):
        super().__init__(browser_data_dir, task_id)
        self.mastodon_url = settings.MASTODON_URL

    def extract_title(self, content: str) -> str:
        """Extract title from content.

        First 200 chars max, but will not exceed 300 characters (Mastodon limit
        for titles).
        """
        content = self.normalize_content(content)
        title = content[:200].strip()

        # Remove trailing period if present (professional tone requirement)
        if title.endswith("."):
            title = title[:-1]

        # Truncate if exceeded max_length
        if len(title) > 300:
            title = title[:300].strip()
            if title.endswith("."):
                title = title[:-1]

        return title

    def extract_summary(self, content: str, title: str) -> str:
        """Extract summary from remaining content.

        Max 3000 characters (Mastodon limit for status updates).
        """
        content = self.normalize_content(content)

        # Remove the title from the beginning
        if content.startswith(title):
            content = content[len(title) :].lstrip()

        # Remove excessive whitespace
        content = re.sub(r"\s+", " ", content).strip()

        # Truncate if exceeded max_length
        if len(content) > 3000:
            content = content[:3000].strip()

        # Remove trailing period if present (professional tone requirement)
        if content.endswith("."):
            content = content[:-1]

        return content

    def format_post(
        self, content: str, tags: list[str], link: str | None = None
    ) -> str:
        """Format Mastodon toot with title, summary, hashtags, and article link.

        Rules:
        - Title: First 200 chars (max 300), no trailing period
        - Summary: Remaining content (max 3000), no trailing period
        - Hashtags: Max 5, camelCase, no duplicates
        - Article link: Included at the end
        """
        # Extract title and summary
        title = self.extract_title(content)
        summary = self.extract_summary(content, title)

        # Only caller-supplied tags are appended: tags written in the content
        # stay where the author put them, and extracting them here duplicated
        # them in the rendered draft (and therefore in the composer).
        formatted_hashtags = []
        seen = set()
        for tag in (tags or [])[: self.FIELD_LIMITS["tags"]["max_count"]]:
            if tag in seen:
                continue
            seen.add(tag)
            formatted_hashtags.append(tag)

        # Build post parts (no delays here - they're in post method)
        post_parts = []

        # Add title (without trailing period)
        if title:
            post_parts.append(title)

        # Add summary (without trailing period)
        if summary:
            post_parts.append(summary)

        # Add hashtags
        if formatted_hashtags:
            post_parts.append(" ".join(formatted_hashtags))

        # Add article link at the end
        if link:
            post_parts.append(link)

        # Combine all parts
        final_content = " ".join(post_parts)

        return final_content

    COMPOSER_PLACEHOLDERS = ("What's on your mind?", "What would you like to say?")
    CLASSIC_COMPOSER_SELECTOR = (
        ".compose-form__autosuggest-wrapper textarea, "
        ".compose-form__autosuggest-wrapper div[contenteditable='true']"
    )
    # mastodon.social's deck UI renders no composer on its pages; the composer is
    # its own route, and the classic modal route redirects there.
    COMPOSE_PATHS = ("/statuses/new", "/web/statuses/new")

    async def find_composer(self, page: Any) -> Any:
        """Return the composer field, opening the composer route when needed."""
        for placeholder in self.COMPOSER_PLACEHOLDERS:
            composer = page.get_by_placeholder(placeholder)
            if await composer.count():
                return composer.first
        classic = page.locator(self.CLASSIC_COMPOSER_SELECTOR)
        if await classic.count():
            return classic.first
        base = self.mastodon_url.rstrip("/")
        for path in self.COMPOSE_PATHS:
            await page.goto(f"{base}{path}")
            await self.random_delay(0.4, 1.2)
            for placeholder in self.COMPOSER_PLACEHOLDERS:
                composer = page.get_by_placeholder(placeholder)
                if await composer.count():
                    return composer.first
        raise ValueError("Compose area not found")

    async def compose(
        self, content: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Open Mastodon, type the stored draft verbatim into the composer, and stop.

        Formatting happens once in ``render_draft``; this method never re-formats
        or normalizes, so the composer receives exactly the stored draft.
        No publish control is located or clicked, so this cannot publish.
        """
        options = options or {}
        text = content

        self.ensure_profile()
        self.log_event(f"Composing on Mastodon: {text[:50]}...")

        async with BrowserProvider(
            self.browser_data_dir, task_id=self.task_id
        ) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(self.mastodon_url)
            await self.random_delay(0.5, 2.5)
            composer = await self.find_composer(page)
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
            "platform": "mastodon",
            "character_count": len(text),
            **evidence,
        }
