"""Which URLs prove a post, and recording the real link by hand."""

import re
from typing import Any
from urllib.parse import urlsplit

from autonomedia.core.config import settings
from autonomedia.core.database import (
    AttemptNotLinkable,
    get_content,
    record_publish_link,
)
from autonomedia.publish.errors import PublishConflict, PublishInvalid, PublishNotFound

# Each platform exposes its permalink in a different URL shape.
PERMALINKS = {
    # /@user/123, /@user@host/123 (Mastodon 4.6 UI) and /web/@user/123.
    "mastodon": re.compile(r"/(?:web/)?@[^/]+/(\d+)(?:$|[?#])"),
    # /user/status/123 (x.com and twitter.com).
    "x": re.compile(r"/[^/]+/status/(\d+)(?:$|[?#])"),
    # /profile/<handle>/post/<rkey>.
    "bluesky": re.compile(r"/profile/[^/]+/post/[A-Za-z0-9]+(?:$|[?#])"),
    # /@user/post/<shortcode>.
    "threads": re.compile(r"/@[^/]+/post/[A-Za-z0-9_-]+(?:$|[?#])"),
    # /feed/update/urn:li:(share|ugcPost|activity):<id>[/].
    "linkedin": re.compile(
        r"/feed/update/urn:li:(?:share|ugcPost|activity):\d+/?(?:$|[?#])"
    ),
    # /<page>/posts/<id|pfbid…> or /permalink.php?story_fbid=<id>.
    "facebook_pages": re.compile(
        r"/(?:posts/(?:\d+|pfbid[0-9A-Za-z]+)|permalink\.php\?story_fbid=\w+)"
        r"(?:$|[?#&/])"
    ),
}


def is_permalink(platform: str, url: str) -> bool:
    """Return True when ``url`` is a published-post URL for ``platform``."""
    pattern = PERMALINKS.get(platform)
    return bool(pattern and pattern.search(url))


def _site_host(platform: str) -> str:
    host = urlsplit(settings.platform_url(platform)).hostname or ""
    return host.removeprefix("www.")


def record_link(content_id: str, attempt_id: int, url: str) -> dict[str, Any]:
    """Give an attempt the real link of its post, checked against the platform.

    The link must be a post permalink on the platform's own site; anything
    else is refused (``PublishInvalid``, 422) before the database changes; an
    attempt that clicked nothing is refused with ``PublishConflict`` (409).
    """
    content = get_content(content_id)
    if content is None:
        raise PublishNotFound(f"content {content_id} not found")
    platform = content["platform"]
    link = (url or "").strip()
    parts = urlsplit(link)
    site = _site_host(platform)
    host = (parts.hostname or "").removeprefix("www.")
    if parts.scheme not in ("http", "https") or not (
        host == site or host.endswith(f".{site}")
    ):
        raise PublishInvalid(f"that is not a {platform} link (expected {site})")
    if not is_permalink(platform, link):
        raise PublishInvalid(
            f"that is not a link to one {platform} post; open the post itself "
            "and copy its address"
        )
    try:
        return record_publish_link(content_id, attempt_id, link)
    except AttemptNotLinkable as exc:
        raise PublishConflict(str(exc)) from exc
