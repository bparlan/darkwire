"""M34S1: Blossom uploads signed with the Nostr key (BUD-02, BUD-11).

Every request goes to an ``httpx.MockTransport``: nothing reaches a server.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time

import httpx
import pytest

from autonomedia import apis
from autonomedia.apis import ApiError, blossom, nostr
from autonomedia.core.config import registry
from autonomedia.core.database import init_db

SECRET = bytes(31) + b"\x01"
DATA = b"\x89PNG fake image bytes"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    init_db()
    monkeypatch.setenv("NOSTR_SECRET_KEY", SECRET.hex())


def _server(answer):
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer(request)

    return httpx.MockTransport(route), seen


def _upload(transport) -> blossom.Blob:
    async def go():
        async with apis.http_client(transport) as client:
            return await blossom.upload(client, DATA, "image/png")

    return asyncio.run(go())


def _decode(header: str) -> dict:
    token = header.removeprefix("Nostr ")
    return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))


def test_upload_puts_the_bytes_with_a_signed_kind_24242_authorization():
    digest = hashlib.sha256(DATA).hexdigest()

    def answer(request):
        return httpx.Response(
            201,
            json={
                "url": f"https://blossom.primal.net/{digest}.png",
                "sha256": digest,
                "size": len(DATA),
                "type": "image/png",
                "uploaded": int(time.time()),
            },
        )

    transport, seen = _server(answer)
    blob = _upload(transport)
    assert blob.url.endswith(f"{digest}.png") and blob.sha256 == digest
    request = seen[0]
    assert request.method == "PUT"
    assert str(request.url) == "https://blossom.primal.net/upload"
    assert request.content == DATA
    assert request.headers["Content-Type"] == "image/png"
    assert request.headers["X-SHA-256"] == digest
    event = _decode(request.headers["Authorization"])
    assert event["kind"] == 24242 and nostr.verify_event(event)
    tags = {tag[0]: tag[1] for tag in event["tags"]}
    assert tags["t"] == "upload" and tags["x"] == digest
    assert int(tags["expiration"]) > time.time()


def test_a_refusal_or_a_changed_blob_is_an_error():
    transport, _ = _server(
        lambda r: httpx.Response(413, headers={"X-Reason": "too large"})
    )
    with pytest.raises(ApiError, match="too large") as refused:
        _upload(transport)
    assert refused.value.status == 422

    transport, _ = _server(
        lambda r: httpx.Response(
            201, json={"url": "https://blossom.primal.net/x.png", "sha256": "0" * 64}
        )
    )
    with pytest.raises(ApiError, match="changed the image"):
        _upload(transport)


def test_missing_names_what_is_needed(monkeypatch):
    assert blossom.missing() is None
    registry.save({"blossom_server": "http://plain.example"})
    assert "https" in blossom.missing()
    registry.save({"blossom_server": "https://blossom.example/"})
    assert blossom.server() == "https://blossom.example"
    monkeypatch.delenv("NOSTR_SECRET_KEY")
    monkeypatch.setattr(nostr, "remote_signer", lambda: None)
    assert "connect Nostr" in blossom.missing()


def test_noting_uploads_names_the_blob_on_a_later_error_and_keeps_its_type():
    """Audit C7: an error after an upload says where the image stays public."""
    digest = hashlib.sha256(DATA).hexdigest()
    url = f"https://blossom.example/{digest}.png"
    transport, _seen = _server(
        lambda request: httpx.Response(201, json={"url": url, "sha256": digest})
    )

    async def go(fail_after_upload: bool):
        async with apis.http_client(transport) as client:
            with blossom.noting_uploads():
                if fail_after_upload:
                    await blossom.upload(client, DATA, "image/png")
                raise apis.AuthError("post refused", 401)

    with pytest.raises(apis.AuthError) as noted:
        asyncio.run(go(True))
    assert noted.value.status == 401
    assert str(noted.value).startswith("post refused (")
    assert url in str(noted.value) and digest in str(noted.value)
    with pytest.raises(apis.AuthError) as plain:
        asyncio.run(go(False))
    assert str(plain.value) == "post refused"
    # Outside a block, uploads are not collected.
    assert _upload(transport).url == url
