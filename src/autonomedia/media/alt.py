"""Alt-text drafts for attached images (M32S1).

The vision model proposes; the operator saves (``media.set_alt``). Off when
model rewrites are off or no vision model is set: alt text is then written
by hand, and nothing else changes.
"""

from __future__ import annotations

import asyncio
import base64

from autonomedia.core.config import settings
from autonomedia.media.fit import fit
from autonomedia.media.limits import JPEG, MB, Limits

ALT_MAX_CHARS = 1000
ALT_PREVIEW_EDGE = 1024
ALT_MAX_TOKENS = 300
ALT_TIMEOUT_SECONDS = 60.0
_PREVIEW = Limits(2 * MB, ALT_PREVIEW_EDGE, frozenset({JPEG}))

PROMPT = (
    "Write alt text for this image for a social media post. Describe what "
    "matters for someone who cannot see it, in one to three plain sentences. "
    "Transcribe any important text in the image. Do not start with "
    "'Image of' or 'Picture of'. Answer with the alt text only."
)


class AltUnavailable(RuntimeError):
    """AI alt text is off: no gateway, AI disabled, or no vision model."""


def available() -> bool:
    """True when AI is on and a vision model is set."""
    from autonomedia.ai import freellmapi

    return freellmapi.enabled() and bool(settings.freellmapi_vision_model)


async def draft_alt(data: bytes) -> str:
    """Proposed alt text for an image's bytes; never saved here."""
    from autonomedia.ai import freellmapi

    if not available():
        raise AltUnavailable(
            "AI alt text needs model rewrites on and an alt-text model "
            "(Setup → Settings, Advanced); write the alt text yourself"
        )
    preview = await asyncio.to_thread(fit, data, _PREVIEW)  # CPU work off the loop
    url = f"data:{preview.mime};base64,{base64.b64encode(preview.data).decode()}"
    text = await freellmapi.describe_image(
        url, PROMPT, max_tokens=ALT_MAX_TOKENS, timeout_seconds=ALT_TIMEOUT_SECONDS
    )
    text = " ".join(text.split()).strip().strip('"')
    return text[:ALT_MAX_CHARS]
