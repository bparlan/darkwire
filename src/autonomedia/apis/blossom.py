"""Blossom: public image hosting signed with the operator's Nostr key (M34).

Platforms that take an image only as a public URL (Nostr, Farcaster; Threads
and Buffer in M34S2) get one here: ``PUT /upload`` on the configured server
(BUD-02) with an ``Authorization: Nostr <token>`` header (BUD-11), where the
token is a signed kind 24242 event with ``t=upload``, the blob's ``x`` hash
and an ``expiration``. The server answers with a blob descriptor whose
``url`` serves the exact bytes uploaded.

Uploads are public by design: anyone with the URL can see the image, and it
stays on the server after a post is deleted.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from dataclasses import dataclass

import httpx

from autonomedia.apis import ApiError, check
from autonomedia.core.config import settings

AUTH_KIND = 24242
AUTH_TTL_SECONDS = 300


@dataclass(frozen=True)
class Blob:
    """An uploaded blob: its public URL, hash, size and type."""

    url: str
    sha256: str
    size: int
    mime: str


def server() -> str:
    """The configured Blossom server, without a trailing slash."""
    return settings.blossom_server.rstrip("/")


def missing() -> str | None:
    """Why uploads cannot run now, or ``None``."""
    from autonomedia.apis import nostr

    if not server().startswith("https://"):
        return "set a Blossom server (https://) in Settings → Publishing"
    if not nostr.has_key():
        return "connect Nostr: its key signs Blossom uploads"
    return None


def _token(event: dict[str, object]) -> str:
    raw = json.dumps(event, separators=(",", ":"), ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


async def upload(client: httpx.AsyncClient, data: bytes, mime: str) -> Blob:
    """Upload ``data`` and return its blob; ``ApiError`` when refused or unclear.

    Callers run this inside ``before_send``: nothing is posted yet.
    """
    from autonomedia.apis import nostr

    gap = missing()
    if gap:
        raise ApiError(f"Blossom: {gap}", 422)
    digest = hashlib.sha256(data).hexdigest()
    event = await nostr.signed_event(
        AUTH_KIND,
        "Upload image",
        [
            ["t", "upload"],
            ["x", digest],
            ["expiration", str(int(time.time()) + AUTH_TTL_SECONDS)],
        ],
    )
    response = await client.put(
        f"{server()}/upload",
        content=data,
        headers={
            "Content-Type": mime,
            "X-SHA-256": digest,
            "Authorization": f"Nostr {_token(event)}",
        },
    )
    if response.status_code in (401, 402, 403, 413, 415):
        reason = response.headers.get("X-Reason") or f"HTTP {response.status_code}"
        raise ApiError(f"Blossom upload refused by {server()}: {reason}", 422)
    body = check(response, "Blossom upload")
    url = str(body.get("url") or "")
    if not url.startswith("https://"):
        raise ApiError("Blossom upload: the answer has no https url", None)
    if str(body.get("sha256") or digest) != digest:
        raise ApiError("Blossom upload: the server changed the image", None)
    return Blob(url, digest, int(body.get("size") or len(data)), mime)
