"""Bluesky composer handler.

Bluesky's web app (read from bsky.app, Dec 2026) has no composer on the feed:
"What's up?" is only a prompt and **New post** opens a dialog holding a
ProseMirror editor (its submit control is publish's business, in
``publish.browser_flow``). After posting the app stays on the feed, so
the proof is the newest matching post on the profile page, whose items are
``[data-testid="feedItem-by-<handle>"]`` linking ``/profile/<handle>/post/<rkey>``.
"""

import re
from datetime import datetime
from typing import Any

from autonomedia.browser.provider import BrowserProvider
from autonomedia.core.config import settings
from autonomedia.core.platform.base import PlatformHandler
from autonomedia.core.platform.proof import post_texts


class BlueskyHandler(PlatformHandler):
    """Type a stored draft into Bluesky's composer; publish stays in ``publish``."""

    CHARACTER_LIMITS = {"post": 300, "reply": 300, "quote": 300}
    FIELD_LIMITS = {
        "tags": {"max_count": 3, "max_length": 25},
        "description": {"max_length": 300},
    }
    LIMIT = 300
    COMPOSER_PLACEHOLDERS = ("What's up?", "Share your thoughts", "Write something")
    CLASSIC_COMPOSER_SELECTOR = (
        "div.ProseMirror[contenteditable='true'], "
        "div[contenteditable='true'][data-lexical-editor='true'], "
        "div[contenteditable='true']"
    )
    OPEN_COMPOSER_BUTTONS = ("New post", "Compose new post")
    COMPOSER_WAIT_MS = 10_000
    PROOF_ATTEMPTS = 6
    PROOF_WAIT_MS = 2_500

    def format_post(
        self, content: str, tags: list[str], link: str | None = None
    ) -> str:
        """Render one post: body, supplied tags, then the link."""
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
        """The open editor, opening the New post dialog first when needed."""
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
        """Find the new post on the profile by its whole text.

        Bluesky shortens displayed links, so the text between them must all
        be in the feed item (``post_texts``). The feed shows no
        machine-readable post time, so ``not_before`` is not checked here.
        """
        base = settings.platform_url("bluesky").rstrip("/")
        handle = handle.lstrip("@")
        needles = post_texts(body)
        if not needles:
            return None
        post_link = re.compile(rf"/profile/{re.escape(handle)}/post/[A-Za-z0-9]+$")
        for attempt in range(self.PROOF_ATTEMPTS):
            if attempt:
                await page.wait_for_timeout(self.PROOF_WAIT_MS)
            try:
                await page.goto(f"{base}/profile/{handle}")
            except Exception:  # noqa: BLE001 - a slow load: try again
                continue
            await page.wait_for_timeout(1_500)
            items = page.locator(f"[data-testid='feedItem-by-{handle}']")
            for index in range(min(await items.count(), 10)):
                item = items.nth(index)
                text = " ".join((await item.inner_text()).split())
                if not all(needle in text for needle in needles):
                    continue
                anchors = item.locator("a[href]")
                for anchor in range(await anchors.count()):
                    href = await anchors.nth(anchor).get_attribute("href") or ""
                    path = href.split("?", 1)[0]
                    if post_link.search(path):
                        return href if href.startswith("http") else base + path
        return None

    async def compose(
        self, content: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Type the stored draft verbatim and capture evidence."""
        options = options or {}
        self.ensure_profile()
        self.log_event(f"Composing on Bluesky: {content[:50]}...")
        async with BrowserProvider(
            self.browser_data_dir, task_id=self.task_id
        ) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(settings.platform_url("bluesky"))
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
            "platform": "bluesky",
            "character_count": len(content),
            **evidence,
        }
