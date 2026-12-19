"""Browser platform handler registry.

``get_handler`` returns the Playwright handler that types a draft into one
platform's composer. Submitting is separate: only ``autonomedia.publish``
locates and clicks a publish control.
"""

import logging

from autonomedia.core.platform.base import PlatformHandler


# Lazy imports to avoid circular dependencies
def handler_classes() -> dict[str, type[PlatformHandler]]:
    """The one map of platform key -> Playwright handler class (audit B4).

    ``scheduler.compose``, ``content.render`` and ``get_handler`` all read it;
    adding a platform means adding its handler here (and its
    ``core/config/platforms.py`` entry).
    """
    from autonomedia.platforms.bluesky.task_handler import BlueskyHandler
    from autonomedia.platforms.facebook_pages.task_handler import (
        FacebookPagesHandler,
    )
    from autonomedia.platforms.farcaster.task_handler import FarcasterHandler
    from autonomedia.platforms.lens.task_handler import LensHandler
    from autonomedia.platforms.linkedin.task_handler import LinkedInHandler
    from autonomedia.platforms.mastodon.task_handler import MastodonHandler
    from autonomedia.platforms.nostr.task_handler import NostrHandler
    from autonomedia.platforms.threads.task_handler import ThreadsHandler
    from autonomedia.platforms.x.task_handler import XHandler

    return {
        "bluesky": BlueskyHandler,
        "facebook_pages": FacebookPagesHandler,
        "farcaster": FarcasterHandler,
        "linkedin": LinkedInHandler,
        "mastodon": MastodonHandler,
        "nostr": NostrHandler,
        "lens": LensHandler,
        "threads": ThreadsHandler,
        "x": XHandler,
    }


_get_handlers = handler_classes  # the old private name


logger = logging.getLogger("platform_abstraction")


# Handler registry (lazy loaded)
HANDLERS: dict[str, type[PlatformHandler]] = {}
_registered = False


def _ensure_handlers_registered() -> None:
    """Register handlers if not already registered."""
    global HANDLERS, _registered
    if not _registered:
        handlers_dict = handler_classes()
        HANDLERS.update(handlers_dict)
        _registered = True


def get_handler(
    platform_name: str, browser_data_dir: str, task_id: str | None = None
) -> PlatformHandler:
    """Get platform handler instance by name.

    Args:
        platform_name: Name of the platform (linkedin, x, etc.)
        browser_data_dir: Browser profile directory
        task_id: Optional task ID for logging

    Returns:
        PlatformHandler instance

    Raises:
        ValueError: If platform is not supported
    """
    # Ensure handlers are registered
    _ensure_handlers_registered()

    platform_name = platform_name.lower()

    if platform_name not in HANDLERS:
        supported = ", ".join(sorted(HANDLERS.keys()))
        raise ValueError(
            f"Unsupported platform '{platform_name}'. Supported platforms: {supported}"
        )

    HandlerClass = HANDLERS[platform_name]
    return HandlerClass(browser_data_dir=browser_data_dir, task_id=task_id)


# Platform constraints configuration
