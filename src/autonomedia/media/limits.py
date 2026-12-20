"""Per-platform image limits (M32S1).

Mastodon, Bluesky and Lens were confirmed against their docs in M33; the
others are from 2026 guides until M34 confirms them. Mastodon's real limits
are read from the instance at upload time; the figures here are the
mastodon.social values, used when the instance does not say.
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
    max_pixels: int | None = None  # width x height (Mastodon's matrix limit)


PLATFORM_LIMITS: dict[str, Limits] = {
    # Mastodon's own limits are read from the instance at upload time.
    "mastodon": Limits(16 * MB, 4096, STILL, max_pixels=33_177_600),
    # The embed lexicon's blob cap was 1,000,000 bytes (raised later by some
    # accounts); fitting to the lower figure works on every PDS.
    "bluesky": Limits(1_000_000, 2000, STILL),
    "threads": Limits(8 * MB, 4096, JPEG_PNG),
    "x": Limits(5 * MB, 4096, STILL),
    "linkedin": Limits(5 * MB, 4096, JPEG_PNG),
    "facebook_pages": Limits(4 * MB, 4096, JPEG_PNG),
    # Hosted on Blossom (M34): kept small, since readers load it from there.
    "farcaster": Limits(5 * MB, 4096, STILL),
    "nostr": Limits(5 * MB, 4096, STILL),
    # Grove takes up to 125 MB; a feed image needs far less.
    "lens": Limits(8 * MB, 4096, STILL),
}
