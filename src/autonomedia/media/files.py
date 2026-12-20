"""Ingest the operator's image files (M32S1).

An accepted file is decoded, turned upright by its EXIF orientation, and
re-encoded without EXIF, XMP or text chunks, so no location or camera data
ever leaves the machine. The stored copy is named by the SHA-256 of its
bytes in ``settings.media_dir``; the same image gives the same row.
"""

from __future__ import annotations

import hashlib
import io
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from autonomedia.core.config.settings import settings
from autonomedia.media.limits import JPEG, MB, PNG, WEBP

MAX_SOURCE_BYTES = 20 * MB
MAX_PIXELS = 40_000_000
STORE_JPEG_QUALITY = 95

_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": (JPEG, "jpg"),
    "PNG": (PNG, "png"),
    "WEBP": (WEBP, "webp"),
}


class MediaRefused(ValueError):
    """The file is not an image Darkwire accepts; the message says why."""


@dataclass(frozen=True)
class Stripped:
    """A re-encoded image without metadata, ready to store."""

    data: bytes
    mime: str
    ext: str
    width: int
    height: int


def open_image(data: bytes) -> Image.Image:
    """Decode ``data`` as an image within the pixel limit, or refuse."""
    if not data:
        raise MediaRefused("the file is empty")
    if len(data) > MAX_SOURCE_BYTES:
        raise MediaRefused(
            f"the file is {len(data) / MB:.1f} MB; "
            f"the limit is {MAX_SOURCE_BYTES // MB} MB"
        )
    try:
        image = Image.open(io.BytesIO(data))
        width, height = image.size
        if width * height > MAX_PIXELS:
            raise MediaRefused(
                f"the image is {width}x{height}; "
                f"the limit is {MAX_PIXELS // 1_000_000} megapixels"
            )
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise MediaRefused(f"not a readable image: {exc}") from None
    return image


def strip(data: bytes) -> Stripped:
    """Re-encode an accepted image upright and without metadata."""
    image = open_image(data)
    fmt = image.format or ""
    if fmt not in _FORMATS:
        raise MediaRefused(
            f"{fmt or 'this format'} is not accepted; use JPEG, PNG or WebP"
        )
    mime, ext = _FORMATS[fmt]
    upright = ImageOps.exif_transpose(image) or image
    out = io.BytesIO()
    if fmt == "JPEG":
        if upright.mode not in ("RGB", "L"):
            upright = upright.convert("RGB")
        upright.save(out, "JPEG", quality=STORE_JPEG_QUALITY, optimize=True)
    elif fmt == "PNG":
        upright.save(out, "PNG", optimize=True)
    else:
        lossless = bool(image.info.get("lossless"))
        upright.save(out, "WEBP", lossless=lossless, quality=STORE_JPEG_QUALITY)
    return Stripped(out.getvalue(), mime, ext, upright.width, upright.height)


def ingest(data: bytes) -> dict[str, Any]:
    """Strip, store and record one image; returns its ``media`` row."""
    from autonomedia.core.database import store_media

    stripped = strip(data)
    digest = hashlib.sha256(stripped.data).hexdigest()
    folder = settings.media_dir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest}.{stripped.ext}"
    if not path.exists():
        temp = path.with_suffix(path.suffix + ".part")
        temp.write_bytes(stripped.data)
        temp.replace(path)
    return store_media(
        str(uuid.uuid4()),
        digest,
        str(path),
        stripped.mime,
        stripped.width,
        stripped.height,
        len(stripped.data),
    )


def stored_file(row: dict[str, Any]) -> Path | None:
    """The stored file for a ``media`` row, only when it is inside the media dir."""
    path = Path(str(row["path"])).resolve()
    root = settings.media_dir.resolve()
    if root not in path.parents or not path.is_file():
        return None
    return path
