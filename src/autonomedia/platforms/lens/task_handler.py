"""Lens handler: render rules only. Posts go through the Lens API.

There is no browser path: ``compose`` refuses, and the platform is always on
the API transport (``apis.API_ONLY``). Lens sets no protocol length limit;
drafts are kept to 1000 characters so they read well in every Lens app.
"""

from typing import Any

from autonomedia.core.platform.base import PlatformHandler


class LensHandler(PlatformHandler):
    """Format Lens drafts to 1000 characters; it has no browser composer."""

    CHARACTER_LIMITS = {"post": 1000, "reply": 1000}
    FIELD_LIMITS = {
        "tags": {"max_count": 4, "max_length": 32},
        "description": {"max_length": 1000},
    }
    LIMIT = 1000

    def format_post(
        self, content: str, tags: list[str], link: str | None = None
    ) -> str:
        """Body, then tags, then the link; the body is cut to fit."""
        body = " ".join(content.split()).strip()
        suffix = " ".join(
            part for part in (" ".join(tags), (link or "").strip()) if part
        )
        suffix = f" {suffix}" if suffix else ""
        if len(body) + len(suffix) <= self.LIMIT:
            return body + suffix
        room = max(0, self.LIMIT - len(suffix) - 3)
        return body[:room].rstrip() + "..." + suffix

    async def compose(
        self, content: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Refuse: this platform posts through its API, never a browser.

        Raises:
            ValueError: Always.
        """
        raise ValueError("Lens has no browser composer: posts go through its API")
