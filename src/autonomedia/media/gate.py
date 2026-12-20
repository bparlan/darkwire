"""Holds for drafts that carry an image (M32S1).

A draft with an image never posts without it. Until a platform's upload
route ships (M33 native, M34 through Blossom), a draft with an image is held
there; the schedule view lists the reason and the publish preflight refuses.
"""

from __future__ import annotations

from typing import Any

# Platforms whose publish path uploads the draft's image. Empty in M32;
# M33 and M34 add platforms as their routes ship.
IMAGE_PLATFORMS: frozenset[str] = frozenset()

NO_ALT_REASON = "image has no approved alt text; approve the draft again"


def media_blocker(content: dict[str, Any]) -> str | None:
    """Why a draft's image keeps it from posting now, or ``None``."""
    if not content.get("media_id"):
        return None
    if not str(content.get("media_alt") or "").strip():
        return NO_ALT_REASON
    platform = content["platform"]
    if platform not in IMAGE_PLATFORMS:
        return (
            f"images are not yet supported on {platform}; "
            "detach the image and redraft to post text only"
        )
    return None
