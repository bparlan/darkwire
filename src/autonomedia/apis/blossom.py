"""Blossom: public image hosting signed with the operator's Nostr key (M34).

Platforms that take an image only as a public URL (Nostr, Farcaster; Threads
and Buffer in M34S2) get one here: ``PUT /upload`` on the configured server
(BUD-02) with an ``Authorization: Nostr <token>`` header (BUD-11), where the
token is a signed kind 24242 event with ``t=upload``, the blob's ``x`` hash
and an ``expiration``. The server answers with a blob descriptor whose
``url`` serves the exact bytes uploaded.

Uploads are public by design: anyone with the URL can see the image, and it
stays on the server after a post is deleted. When a post fails after its
image was uploaded, :func:`noting_uploads` adds the blob's URL and hash to
the error, so the attempt records where the image stays public (audit C7).
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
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


# The blobs uploaded inside the current ``noting_uploads`` block, if any.
_uploaded: ContextVar[list[Blob] | None] = ContextVar("blossom_uploaded", default=None)


def left_public(blobs: list[Blob]) -> str:
    """The note an error carries for images left on Blossom."""
    return "; ".join(
        f"the image stays public on Blossom at {blob.url} (sha256 {blob.sha256})"
        for blob in blobs
    )


@contextmanager
def noting_uploads() -> Iterator[None]:
    """Add the URL and hash of blobs uploaded in the block to an ``ApiError``.

    The error keeps its type and status, so the outcome is unchanged; its
    text, which the publish attempt records, names what stays public.
    """
    token = _uploaded.set([])
    try:
        yield
    except ApiError as exc:
        blobs = _uploaded.get() or []
        if blobs:
            exc.args = (f"{exc} ({left_public(blobs)})", *exc.args[1:])
        raise
    finally:
        _uploaded.reset(token)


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
    blob = Blob(url, digest, int(body.get("size") or len(data)), mime)
    noted = _uploaded.get()
    if noted is not None:
        noted.append(blob)
    return blob
