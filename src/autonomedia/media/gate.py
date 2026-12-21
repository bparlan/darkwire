"""Holds for drafts that carry an image (M32S1).

A draft with an image never posts without it. A draft whose image has no
approved alt text, whose file is gone, or whose platform cannot take it now
is held; the schedule view lists the reason and the publish preflight refuses.
"""

from __future__ import annotations

from typing import Any

# Platforms that take an image only as a public URL, hosted on Blossom (M34).
# X, LinkedIn and Facebook post images only through Buffer (their API route).
HOSTED_PLATFORMS: frozenset[str] = frozenset(
    {"farcaster", "nostr", "threads", "x", "linkedin", "facebook_pages"}
)
# Platforms whose publish path uploads the draft's image: M33 native upload
# (Mastodon, Bluesky, Lens) plus the hosted ones; since M34S2, every platform.
IMAGE_PLATFORMS: frozenset[str] = (
    frozenset({"mastodon", "bluesky", "lens"}) | HOSTED_PLATFORMS
)

NO_ALT_REASON = "image has no approved alt text; approve the draft again"
MISSING_FILE_REASON = (
    "the image file is missing from the media folder; restore it, or detach "
    "the image and redraft"
)


def media_blocker(content: dict[str, Any]) -> str | None:
    """Why a draft's image keeps it from posting now, or ``None``."""
    if not content.get("media_id"):
        return None
    if not str(content.get("media_alt") or "").strip():
        return NO_ALT_REASON
    # Audit B4: a missing file holds this draft instead of failing its attempt,
    # which after three failures would halt the whole platform.
    from autonomedia.core.database import get_media
    from autonomedia.media.files import stored_file

    row = get_media(str(content["media_id"]))
    if row is None or stored_file(row) is None:
        return MISSING_FILE_REASON
    platform = content["platform"]
    from autonomedia.apis import uses_api  # local: keep the gate import-light

    if platform not in IMAGE_PLATFORMS:
        return (
            f"images are not yet supported on {platform}; "
            "detach the image and redraft to post text only"
        )
    if not uses_api(platform):
        return (
            f"images post only through {platform}'s API; switch {platform} "
            "to the API in Settings, or detach the image and redraft"
        )
    if platform in HOSTED_PLATFORMS:
        from autonomedia.apis import blossom

        gap = blossom.missing()
        if gap:
            return f"images on {platform} are hosted on Blossom: {gap}"
    return None
