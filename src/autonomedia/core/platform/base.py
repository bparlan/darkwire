"""Abstract base class for platform handlers."""

import asyncio
import logging
import random
import re
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from autonomedia.core.config import PROJECT_ROOT, settings

logger = logging.getLogger("platform_base")

EVIDENCE_DIR = PROJECT_ROOT / "storage" / "screenshots"

#: Per-key delay range (ms) and pause between words (s) of ``type_like_human``.
#: The slowest pace bounds how long a publish can type; the stale-attempt
#: threshold (``core.database.publish_attempts``) is derived from it.
TYPING_KEY_DELAY_MS = (45.0, 140.0)
TYPING_WORD_PAUSE_SECONDS = (0.15, 0.6)


class ProfileMissing(RuntimeError):
    """No persistent browser profile exists for this platform."""


class PostingDisabled(RuntimeError):
    """Publishing is not implemented: the runtime only composes drafts."""


class IdentityMismatch(ValueError):
    """The browser is signed in, but as someone other than the account to post as."""


class PlatformHandler(ABC):
    """Abstract base class for platform-specific handlers.

    Provides common functionality:
    - BrowserProvider integration with anti-detection
    - Structured logging with timestamps
    - Human-like delays for anti-detection
    - Content normalization

    Each handler owns two contracts: ``format_post`` renders the canonical draft
    body for its platform, and ``compose`` types that rendered text into the
    site's composer without submitting.
    """

    # Publish hooks (see ``publish.browser_flow``). ``start_url`` is where the
    # composer lives; a platform whose site stays on the feed after posting
    # finds the new post's link itself (``published_link``). Both read-only.
    def start_url(self, handle: str | None) -> str:
        """Where the composer opens; by default the platform URL, ``handle`` unused."""
        return settings.platform_url(self.get_platform_name())

    async def published_link(
        self,
        page: Any,
        handle: str,
        body: str,
        *,
        not_before: datetime | None = None,
    ) -> str | None:
        """The permalink of the post just published, or ``None`` if unseen.

        ``body`` is matched in full (not by its opening words), and a post
        whose page shows a time before ``not_before`` (the click, less a
        little clock skew) is an older post, never this one (audit A9).
        """
        return None

    # The platform key (``PLATFORM_META``) when the class name does not give
    # it: ``FacebookPagesHandler`` is ``facebook_pages``, not ``facebookpages``.
    PLATFORM: str = ""

    # Platform-specific constants (default values, can be overridden)
    CHARACTER_LIMITS: dict[str, int] = {
        "max_length": 280,
        "title_length": 200,
        "summary_length": 3000,
    }

    FIELD_LIMITS: dict[str, dict[str, int]] = {
        "tags": {
            "max_count": 5,
            "max_length": 25,
        },
        "description": {
            "max_length": 3000,
        },
    }

    def __init__(self, browser_data_dir: str, task_id: str | None = None):
        """Initialize platform handler.

        Args:
            browser_data_dir: Directory for browser profile data
            task_id: Optional task identifier for logging
        """
        self.browser_data_dir = browser_data_dir
        self.task_id = task_id

    def log_event(self, message: str, level: str = "info", **kwargs: Any) -> None:
        """Log structured event with timestamp, task ID, and platform name.

        Args:
            message: Log message
            level: Log level (info, warning, error, etc.)
            **kwargs: Additional metadata to include in log
        """

        getattr(logger, level)(
            f"{message} | platform={self.get_platform_name()} | task_id={self.task_id}"
        )

    @abstractmethod
    def format_post(
        self, content: str, tags: list[str], link: str | None = None
    ) -> str:
        """Render the canonical draft body with this platform's own rules.

        ``content`` is the raw body an idea produced; ``tags`` and ``link`` are
        the caller-supplied envelope. Handlers split, truncate and join as their
        platform requires. Output is deterministic: no clock, RNG, or network.
        """
        pass

    @abstractmethod
    async def compose(
        self, content: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Open the platform composer and type the draft. Never submits.

        ``content`` is the stored draft and is typed verbatim: formatting
        happens once, in ``content.render.render_draft``, before storage.

        Args:
            content: The stored draft text
            options: Runtime knobs (``hold_seconds``); never formatting

        Returns:
            Dictionary with ``status="composed"``, the read-back
            ``observed_text``, the ``evidence_path`` and ``text_matches``
        """
        pass

    def _profile_has_state(self) -> bool:
        """True when the persistent profile dir exists and holds any file."""
        profile = Path(self.browser_data_dir)
        return profile.is_dir() and any(profile.iterdir())

    def ensure_profile(self) -> Path:
        """Return the profile dir, raising if the operator never logged in."""
        profile = Path(self.browser_data_dir)
        if not profile.is_dir() or not any(profile.iterdir()):
            raise ProfileMissing(
                f"no browser profile at {profile}; run the login flow first"
            )
        return profile

    async def validate_auth(self) -> bool:
        """Report local session evidence: a non-empty profile directory.

        Deliberately offline: no browser launch, no HTTP request, no cookie
        decryption. Used only to decide whether composing is possible.
        """
        has_state = self._profile_has_state()
        if not has_state:
            self.log_event(
                f"no profile state in {self.browser_data_dir}", level="warning"
            )
        return has_state

    async def type_like_human(self, locator: Any, text: str) -> None:
        """Type text at human speed: per-key jitter and word-boundary pauses."""
        words = text.split(" ")
        for index, word in enumerate(words):
            chunk = word if index == len(words) - 1 else f"{word} "
            await locator.press_sequentially(
                chunk, delay=random.uniform(*TYPING_KEY_DELAY_MS)
            )
            if index < len(words) - 1:
                await asyncio.sleep(random.uniform(*TYPING_WORD_PAUSE_SECONDS))

    async def read_composer_text(self, locator: Any) -> str:
        """Read back what the composer holds; empty string when unreadable."""
        for reader in ("inner_text", "input_value"):
            method = getattr(locator, reader, None)
            if method is None:
                continue
            try:
                text = await method()
            except Exception:
                continue
            if text:
                return str(text)
        return ""

    def hold_seconds(self, options: dict[str, Any] | None = None) -> float:
        """Seconds the composed draft stays on screen for a human to see."""
        if options and options.get("hold_seconds") is not None:
            return float(options["hold_seconds"])
        return settings.compose_hold_seconds

    async def capture_compose_evidence(
        self,
        locator: Any,
        page: Any,
        *,
        text: str,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Prove the composer holds the draft: read it back and screenshot it."""
        observed = await self.read_composer_text(locator)
        await asyncio.to_thread(EVIDENCE_DIR.mkdir, parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        task = self.task_id or "manual"
        path = EVIDENCE_DIR / f"{task}_{self.get_platform_name()}_{stamp}.png"
        evidence_path: str | None = str(path)
        try:
            await page.screenshot(path=evidence_path)
        except Exception as exc:
            self.log_event(f"evidence screenshot failed: {exc}", level="warning")
            evidence_path = None
        hold = self.hold_seconds(options)
        if hold > 0:
            await asyncio.sleep(hold)
        return {
            "observed_text": observed,
            "evidence_path": evidence_path,
            "text_matches": " ".join(observed.split()) == " ".join(text.split()),
        }

    async def random_delay(
        self, min_delay: float = 0.5, max_delay: float = 2.5
    ) -> None:
        """Add a randomized delay to simulate human behavior.

        Args:
            min_delay: Minimum delay in seconds
            max_delay: Maximum delay in seconds
        """
        delay = random.uniform(min_delay, max_delay)
        await asyncio.sleep(delay)

    def normalize_content(self, content: str) -> str:
        """Normalize content before posting.

        Args:
            content: Raw content to normalize

        Returns:
            Normalized content
        """
        # Strip markdown formatting
        content = content.replace("# ", "").replace("* ", "").replace("- ", "")
        content = content.replace("**", "").replace("*", "")
        content = content.replace("`", "")
        content = content.replace("[", "").replace("]", "")
        content = content.replace("~", "")
        content = content.replace("\\", "")

        # Remove excessive whitespace
        content = re.sub(r"\s+", " ", content).strip()

        return content

    def get_platform_name(self) -> str:
        """Get the platform name for routing, logs and evidence file names.

        Returns:
            ``PLATFORM`` when the class sets it, else the class name without
            ``Handler``, in lowercase.
        """
        return self.PLATFORM or self.__class__.__name__.replace("Handler", "").lower()
