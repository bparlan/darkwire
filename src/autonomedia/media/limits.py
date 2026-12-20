"""Per-platform image limits (M32S1).

The figures come from 2026 platform documentation and guides; each upload
milestone (M33, M34) confirms its platforms' numbers against the platform's
own docs. Mastodon's real limit is read from the instance at upload time;
the figure here is the common default.
"""

from __future__ import annotations

from dataclasses import dataclass

MB = 1024 * 1024
JPEG = "image/jpeg"
PNG = "image/png"
WEBP = "image/webp"
STILL = frozenset({JPEG, PNG, WEBP})
JPEG_PNG = frozenset({JPEG, PNG})


@dataclass(frozen=True)
class Limits:
    """What one platform accepts for a single still image."""

    max_bytes: int
    max_edge: int
    mimes: frozenset[str]


PLATFORM_LIMITS: dict[str, Limits] = {
    "mastodon": Limits(16 * MB, 4096, STILL),
    "bluesky": Limits(2 * MB, 2000, frozenset({JPEG, PNG, WEBP})),
    "threads": Limits(8 * MB, 4096, JPEG_PNG),
    "x": Limits(5 * MB, 4096, STILL),
    "linkedin": Limits(5 * MB, 4096, JPEG_PNG),
    "facebook_pages": Limits(4 * MB, 4096, JPEG_PNG),
    "farcaster": Limits(10 * MB, 4096, STILL),
    "nostr": Limits(10 * MB, 4096, STILL),
    "lens": Limits(8 * MB, 4096, STILL),
}
