"""Threads composer handler.

Read from threads.com (Dec 2026): the feed has no editor. **New thread** opens
a dialog holding a Lexical editor (``role="textbox"``, ``aria-placeholder=
"What's new?"``). The feed also shows a "Post" button of its own, so publish
looks for the submit inside the composer's dialog. Posts on the profile link
to ``/@<handle>/post/<code>``.
"""

import re
from datetime import datetime
from typing import Any

from autonomedia.browser.provider import BrowserProvider
from autonomedia.core.config import settings
from autonomedia.core.platform.base import PlatformHandler
from autonomedia.core.platform.proof import absolute, find_post_link


class ThreadsHandler(PlatformHandler):
    """Type a stored draft into Threads' composer; publish stays in ``publish``."""

    CHARACTER_LIMITS = {"post": 500, "reply": 500}
    FIELD_LIMITS = {
        "tags": {"max_count": 1, "max_length": 50},
        "description": {"max_length": 500},
    }
    LIMIT = 500
    COMPOSER_PLACEHOLDERS = ("Start a thread...", "What's new?", "Write something")
    CLASSIC_COMPOSER_SELECTOR = (
        "div[role='dialog'] div[contenteditable='true'][role='textbox'], "
        "div[contenteditable='true'][data-lexical-editor='true']"
    )
    OPEN_COMPOSER_BUTTONS = ("New thread", "Create")
    COMPOSER_WAIT_MS = 10_000

    def format_post(
        self, content: str, tags: list[str], link: str | None = None
    ) -> str:
        """Render one post: body, tags, then the link, on one line.

        The body's whitespace is folded and it is cut, ending in ``...``, only
        when the whole post would exceed ``LIMIT`` characters.
        """
        parts = [" ".join(content.split()).strip()]
        if tags:
            parts.append(" ".join(tags))
        if link:
            parts.append(link.strip())
        body = parts[0]
        suffix = " ".join(part for part in parts[1:] if part)
        suffix = f" {suffix}" if suffix else ""
        if len(body) + len(suffix) <= self.LIMIT:
            return body + suffix
        room = max(0, self.LIMIT - len(suffix) - 3)
        return body[:room].rstrip() + "..." + suffix

    async def find_composer(self, page: Any) -> Any:
        """The open editor, opening the New thread dialog first when needed."""
        editor = page.locator(self.CLASSIC_COMPOSER_SELECTOR)
        if await editor.count():
            return editor.first
        for name in self.OPEN_COMPOSER_BUTTONS:
            trigger = page.get_by_role("button", name=name, exact=True).first
            if await trigger.count():
                await trigger.click()  # opens the dialog; never a submit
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
        """Find the new post on the profile by its opening text; return its URL."""
        base = settings.platform_url("threads").rstrip("/")
        user = handle.lstrip("@")
        post = rf"/@{re.escape(user)}/post/[A-Za-z0-9_-]+"
        href = await find_post_link(
            page, f"{base}/@{user}", body, post, not_before=not_before
        )
        # A post's media and reply views hang off its address (…/media).
        match = re.search(post, href or "")
        return absolute(base, match.group(0)) if match else None

    async def compose(
        self, content: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Type the stored draft verbatim into Threads' composer; never submit.

        Returns:
            ``status``, ``content``, ``platform``, ``character_count`` and the
            evidence from ``capture_compose_evidence``.

        Raises:
            ProfileMissing: The platform profile was never logged in.
            ValueError: No composer could be found.
        """
        options = options or {}
        self.ensure_profile()
        self.log_event(f"Composing on Threads: {content[:50]}...")
        async with BrowserProvider(
            self.browser_data_dir, task_id=self.task_id
        ) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(settings.platform_url("threads"))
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
            "platform": "threads",
            "character_count": len(content),
            **evidence,
        }
