"""Farcaster handler: render rules only. Farcaster posts through Neynar's API.

There is no browser path: ``compose`` refuses, and the platform is always on
the API transport (``apis.API_ONLY``). A regular cast holds 320 bytes, so the
draft is cut by bytes, not characters.
"""

from typing import Any

from autonomedia.core.platform.base import PlatformHandler

ELLIPSIS = "..."


def _fit(text: str, limit: int) -> str:
    """The longest prefix of ``text`` within ``limit`` UTF-8 bytes."""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    return data[:limit].decode("utf-8", errors="ignore")


class FarcasterHandler(PlatformHandler):
    """Format Farcaster drafts to 320 bytes; it has no browser composer."""

    CHARACTER_LIMITS = {"cast": 320, "reply": 320}
    FIELD_LIMITS = {
        "tags": {"max_count": 2, "max_length": 25},
        "description": {"max_length": 320},
    }
    LIMIT_BYTES = 320

    def format_post(
        self, content: str, tags: list[str], link: str | None = None
    ) -> str:
        """Body, then tags, then the link; the body is cut to fit 320 bytes."""
        body = " ".join(content.split()).strip()
        suffix = " ".join(
            part for part in (" ".join(tags), (link or "").strip()) if part
        )
        suffix = f" {suffix}" if suffix else ""
        if len((body + suffix).encode("utf-8")) <= self.LIMIT_BYTES:
            return body + suffix
        room = self.LIMIT_BYTES - len(suffix.encode("utf-8")) - len(ELLIPSIS)
        return _fit(body, max(0, room)).rstrip() + ELLIPSIS + suffix

    async def compose(
        self, content: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Refuse: this platform posts through its API, never a browser.

        Raises:
            ValueError: Always.
        """
        raise ValueError(
            "Farcaster has no browser composer here: it posts through Neynar's API"
        )
