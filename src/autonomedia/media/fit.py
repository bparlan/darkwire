"""Fit one image within a platform's limits (M32S1); pure, bytes in and out.

Unchanged when it already fits. Otherwise scaled down to the longest edge
allowed and re-encoded: an image with transparent pixels is tried once as PNG
at that edge when the platform takes PNG; otherwise (or when that PNG is too
big) it goes as JPEG flattened on white, the quality stepped down, and then
scaled down further until it fits or reaches ``MIN_EDGE``.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from typing import cast

from PIL import Image

from autonomedia.media.files import open_image, to_eight_bit
from autonomedia.media.limits import JPEG, PNG, WEBP, Limits

MIN_EDGE = 320
QUALITY_STEPS = (90, 85, 80, 72, 64, 56)
SHRINK_STEP = 0.85

_MIME = {"JPEG": JPEG, "PNG": PNG, "WEBP": WEBP}


class FitError(ValueError):
    """The image cannot be brought within the limits; the message says why."""


@dataclass(frozen=True)
class Fitted:
    """The image as a platform will receive it."""

    data: bytes
    mime: str
    width: int
    height: int


OPAQUE = 255


def _alpha_min(image: Image.Image) -> int:
    low, _high = cast(tuple[int, int], image.getchannel("A").getextrema())
    return low


def _has_alpha(image: Image.Image) -> bool:
    """True when some pixel is not fully opaque (audit D2), not just the mode."""
    if image.mode in ("RGBA", "LA", "PA"):
        return _alpha_min(image) < OPAQUE
    if image.mode == "P" and "transparency" in image.info:
        return _alpha_min(image.convert("RGBA")) < OPAQUE
    return False


def _scaled(image: Image.Image, edge: int) -> Image.Image:
    if max(image.size) <= edge:
        return image
    copy = image.copy()
    copy.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    return copy


def _encode(image: Image.Image, mime: str, quality: int) -> bytes:
    out = io.BytesIO()
    if mime == PNG:
        image.save(out, "PNG", optimize=True)
    else:
        if image.mode != "RGB":
            if _has_alpha(image):
                rgba = image.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
                image = flat
            else:
                image = image.convert("RGB")
        image.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()


def fit(data: bytes, limits: Limits) -> Fitted:
    """Return ``data`` within ``limits``, or raise :class:`FitError`."""
    image = open_image(data)
    mime = _MIME.get(image.format or "", "")
    image = to_eight_bit(image)  # a 16-bit file stored before audit D3
    pixels_ok = (
        limits.max_pixels is None or image.width * image.height <= limits.max_pixels
    )
    if (
        mime in limits.mimes
        and len(data) <= limits.max_bytes
        and max(image.size) <= limits.max_edge
        and pixels_ok
    ):
        return Fitted(data, mime, image.width, image.height)
    top = min(max(image.size), limits.max_edge)
    if not pixels_ok and limits.max_pixels is not None:
        scale = math.sqrt(limits.max_pixels / (image.width * image.height))
        top = min(top, int(max(image.size) * scale))
    # Transparency stays when the platform takes PNG; JPEG is the fallback.
    targets = [
        t for t in ((PNG,) if _has_alpha(image) else ()) + (JPEG,) if t in limits.mimes
    ]
    if not targets:
        raise FitError(f"the platform takes none of {sorted(limits.mimes)}")
    for target in targets:
        # PNG is tried at the first edge only when JPEG can follow (audit D2):
        # a full-size JPEG beats a PNG shrunk to a thumbnail.
        png_once = target == PNG and target != targets[-1]
        edge = top  # a small image is tried at its own size before giving up
        while True:
            scaled = _scaled(image, edge)
            steps = (100,) if target == PNG else QUALITY_STEPS
            for quality in steps:
                encoded = _encode(scaled, target, quality)
                if len(encoded) <= limits.max_bytes:
                    return Fitted(encoded, target, scaled.width, scaled.height)
            if edge <= MIN_EDGE or png_once:
                break
            edge = max(MIN_EDGE, int(edge * SHRINK_STEP))
    raise FitError(
        f"cannot fit the image within {limits.max_bytes} bytes above {MIN_EDGE} px"
    )
