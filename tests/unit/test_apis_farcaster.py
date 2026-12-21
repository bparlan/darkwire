"""Farcaster through Neynar: cast, signer check, numbers, inbox, signer setup.

Every request goes to an ``httpx.MockTransport``: nothing reaches Neynar.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

import httpx
import pytest

from autonomedia import apis
from autonomedia.apis import farcaster
from autonomedia.core import sessions
from autonomedia.core.database import init_db
from autonomedia.core.status import FAILED, NEEDS_AUTH, PUBLISHED
from autonomedia.platforms.farcaster.task_handler import FarcasterHandler

# Hardhat's public test phrase: a well-known throwaway, never a real account.
TEST_PHRASE = "test test test test test test test test test test test junk"
TEST_ADDRESS = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
HASH = "0xabcdef1234567890abcdef1234567890abcdef12"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    init_db()
    monkeypatch.setattr(apis, "EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setenv("NEYNAR_API_KEY", "nk")
    monkeypatch.setenv("NEYNAR_SIGNER_UUID", "sig-1")
    farcaster._account.clear()


def _neynar(routes: dict[str, Any]):
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        for key, answer in routes.items():
            if path.endswith(key):
                return answer(request) if callable(answer) else answer
        return httpx.Response(404, json={"message": "not found"})

    return httpx.MockTransport(route), seen


APPROVED = httpx.Response(200, json={"status": "approved", "fid": 42})
USER = httpx.Response(200, json={"users": [{"fid": 42, "username": "me"}]})


def _base(**extra: Any) -> dict[str, Any]:
    return {"/signer/": APPROVED, "/user/bulk/": USER, **extra}


def _publish(transport, text="hello casters"):
    return asyncio.run(
        apis.publish("farcaster", text, "k-1", transport_override=transport)
    )


# --- rendering and routing -------------------------------------------------------
def test_format_post_cuts_by_bytes_not_characters():
    handler = FarcasterHandler("/tmp/unused")
    body = "é" * 400  # 800 bytes
    out = handler.format_post(body, ["#tag"], "https://ex.com")
    assert len(out.encode("utf-8")) <= 320
    assert out.endswith("... #tag https://ex.com")
    short = handler.format_post("short one", [], None)
    assert short == "short one"


def test_farcaster_is_always_on_the_api():
    assert apis.uses_api("farcaster")
    assert apis.transport("farcaster") == apis.API


def test_browser_connect_refuses():
    from autonomedia.browser.connect import connect

    with pytest.raises(ValueError, match="no browser sign-in"):
        asyncio.run(connect("farcaster", handle="@me"))


def test_compose_refuses():
    with pytest.raises(ValueError, match="Neynar"):
        asyncio.run(FarcasterHandler("/tmp/unused").compose("x"))


# --- publish ---------------------------------------------------------------------
def test_publish_casts_with_an_idempotency_key_and_links_the_cast():
    cast = {
        "hash": HASH,
        "text": "hello casters",
        "author": {"fid": 42, "username": "me"},
    }
    transport, seen = _neynar(
        _base(
            **{
                "/cast/": lambda r: httpx.Response(
                    200,
                    json={"success": True, "cast": cast}
                    if r.method == "POST"
                    else {"cast": cast},
                )
            }
        )
    )
    result = _publish(transport)
    assert result["status"] == PUBLISHED
    assert result["url"] == f"https://farcaster.xyz/me/{HASH[:10]}"
    assert result["external_id"] == HASH
    post = next(r for r in seen if r.method == "POST")
    body = json.loads(post.content)
    assert body["signer_uuid"] == "sig-1" and body["text"] == "hello casters"
    assert body["idem"] == farcaster.idem("k-1") and len(body["idem"]) == 16
    assert post.headers["x-api-key"] == "nk"


def test_a_cast_over_320_bytes_is_refused_before_sending():
    transport, seen = _neynar(_base())
    result = _publish(transport, "ü" * 200)  # 400 bytes
    assert result["status"] == FAILED and "320" in result["error"]
    assert not any(r.method == "POST" for r in seen)


def test_an_unapproved_signer_needs_auth():
    pending = httpx.Response(200, json={"status": "pending_approval", "fid": None})
    transport, seen = _neynar(_base(**{"/signer/": pending}))
    result = _publish(transport)
    assert result["status"] == NEEDS_AUTH
    assert "farcaster-signer" in result["error"]
    assert not any(r.method == "POST" for r in seen)


def test_a_refused_key_needs_auth():
    transport, _ = _neynar(
        {"/signer/": httpx.Response(401, json={"message": "bad key"})}
    )
    assert _publish(transport)["status"] == NEEDS_AUTH


def test_missing_settings_need_auth(monkeypatch):
    monkeypatch.delenv("NEYNAR_SIGNER_UUID")
    result = _publish(None)
    assert result["status"] == NEEDS_AUTH and "NEYNAR_SIGNER_UUID" in result["error"]


def test_probe_records_the_handle():
    transport, _ = _neynar(_base())
    result = asyncio.run(apis.probe("farcaster", transport_override=transport))
    assert result["live"] is True and result["handle"] == "@me"
    assert sessions.session_state("farcaster")["transport"] == apis.API


# --- engagement ------------------------------------------------------------------
def test_metrics_and_inbox():
    casts = {
        "result": {
            "casts": [
                {
                    "hash": HASH,
                    "reactions": {"likes_count": 4, "recasts_count": 2},
                    "replies": {"count": 3},
                }
            ]
        }
    }
    notes = {
        "notifications": [
            {
                "type": "reply",
                "cast": {
                    "hash": "0xreply",
                    "text": "nice",
                    "parent_hash": HASH,
                    "timestamp": "2026-12-18T10:00:00Z",
                    "author": {"username": "ann", "display_name": "Ann"},
                },
            },
            {
                "type": "quote",
                "cast": {
                    "hash": "0xquote",
                    "text": "look",
                    "embeds": [{"cast_id": {"fid": 42, "hash": HASH}}],
                    "author": {"username": "bob"},
                },
            },
            {"type": "likes", "reactions": []},
        ]
    }
    transport, seen = _neynar(
        _base(
            **{
                "/casts/": httpx.Response(200, json=casts),
                "/notifications/": httpx.Response(200, json=notes),
            }
        )
    )

    async def run() -> tuple[Any, Any]:
        async with apis.http_client(transport) as client:
            numbers = await farcaster.CLIENT.metrics(client, [HASH])
            items = await farcaster.CLIENT.inbox(client, [HASH])
            return numbers, items

    numbers, items = asyncio.run(run())
    assert numbers[HASH]["likes"] == 4 and numbers[HASH]["reposts"] == 2
    assert numbers[HASH]["replies"] == 3 and numbers[HASH]["quotes"] is None
    reply, quote = items
    assert reply.kind == "reply" and reply.parent_id == HASH
    assert reply.url == "https://farcaster.xyz/ann/0xreply"
    assert quote.kind == "quote" and quote.parent_id == HASH
    note_request = next(r for r in seen if r.url.path.endswith("/notifications/"))
    assert note_request.url.params["fid"] == "42"
    assert note_request.url.params["type"] == "mentions,replies,quotes"


# --- signer setup ----------------------------------------------------------------
def test_sign_key_request_recovers_to_the_custody_address():
    from eth_account import Account
    from eth_account.messages import encode_typed_data

    public_key = "0x" + "11" * 32
    signature, address = farcaster.sign_key_request(
        TEST_PHRASE, 42, public_key, 1_900_000_000, "m/44'/60'/0'/0/0"
    )
    assert address == TEST_ADDRESS
    message = encode_typed_data(
        domain_data=farcaster.EIP712_DOMAIN,
        message_types=farcaster.EIP712_TYPES,
        message_data={
            "requestFid": 42,
            "key": bytes.fromhex("11" * 32),
            "deadline": 1_900_000_000,
        },
    )
    assert Account.recover_message(message, signature=signature) == TEST_ADDRESS


class _NoClient:
    async def __aenter__(self) -> _NoClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


def test_signer_setup_refuses_a_phrase_that_is_not_the_fid_owner(monkeypatch):
    from autonomedia.cli.commands import apis as cli

    monkeypatch.delenv("NEYNAR_SIGNER_UUID")
    registered: list[Any] = []

    async def user(client, fid):
        return {"fid": fid, "username": "me", "custody_address": "0x" + "22" * 20}

    async def create(client):
        registered.append("create")
        return {"signer_uuid": "new", "public_key": "0x" + "11" * 32}

    async def register(*args):
        registered.append(args)
        return {}

    monkeypatch.setattr(apis, "http_client", lambda transport=None: _NoClient())
    monkeypatch.setattr(farcaster, "user", user)
    monkeypatch.setattr(farcaster, "create_signer", create)
    monkeypatch.setattr(farcaster, "register_signer", register)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": TEST_PHRASE)

    args = argparse.Namespace(app_fid=42, path="m/44'/60'/0'/0/0", status=False)
    with pytest.raises(SystemExit, match="not fid 42's custody account"):
        asyncio.run(cli._farcaster_signer(args))
    assert registered == []  # nothing was sent


@pytest.mark.parametrize(
    "typed, says",
    [
        ("", "no recovery phrase was entered"),
        ("only three words", "12 or 24 words; this one has 3"),
        ("zzzz " * 12, "not a valid recovery phrase"),
    ],
)
def test_signer_setup_explains_a_bad_phrase_before_contacting_neynar(
    monkeypatch, typed, says
):
    from autonomedia.cli.commands import apis as cli

    monkeypatch.delenv("NEYNAR_SIGNER_UUID")
    created: list[Any] = []

    async def user(client, fid):
        return {"fid": fid, "username": "me", "custody_address": TEST_ADDRESS.lower()}

    async def create(client):
        created.append(True)
        return {}

    monkeypatch.setattr(apis, "http_client", lambda transport=None: _NoClient())
    monkeypatch.setattr(farcaster, "user", user)
    monkeypatch.setattr(farcaster, "create_signer", create)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": typed)

    args = argparse.Namespace(app_fid=42, path="m/44'/60'/0'/0/0", status=False)
    with pytest.raises(SystemExit) as raised:
        asyncio.run(cli._farcaster_signer(args))
    message = str(raised.value)
    assert says in message and "nothing was sent" in message
    if typed.strip():
        assert typed.split()[0] not in message  # the phrase is never echoed
    assert created == []  # Neynar was not asked for a signer


def test_signer_setup_registers_with_neynar_sponsorship(monkeypatch, capsys):
    from autonomedia.cli.commands import apis as cli

    monkeypatch.delenv("NEYNAR_SIGNER_UUID")
    calls: list[tuple[Any, ...]] = []

    async def user(client, fid):
        return {"fid": fid, "username": "me", "custody_address": TEST_ADDRESS.lower()}

    async def create(client):
        return {"signer_uuid": "new", "public_key": "0x" + "11" * 32}

    async def register(client, uuid, fid, deadline, signature):
        calls.append((uuid, fid, signature))
        return {"signer_approval_url": "https://farcaster.xyz/~/siwf?x"}

    async def signer(client, uuid):
        return {"status": "approved", "fid": 42}

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(apis, "http_client", lambda transport=None: _NoClient())
    monkeypatch.setattr(farcaster, "user", user)
    monkeypatch.setattr(farcaster, "create_signer", create)
    monkeypatch.setattr(farcaster, "register_signer", register)
    monkeypatch.setattr(farcaster, "signer", signer)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": TEST_PHRASE)
    monkeypatch.setattr(cli.asyncio, "sleep", no_wait)

    args = argparse.Namespace(app_fid=42, path="m/44'/60'/0'/0/0", status=False)
    asyncio.run(cli._farcaster_signer(args))

    [(uuid, fid, signature)] = calls
    assert uuid == "new" and fid == 42 and signature.startswith("0x")
    out = capsys.readouterr().out
    assert "NEYNAR_SIGNER_UUID=new" in out
    assert TEST_PHRASE not in out


def test_register_signer_asks_neynar_to_sponsor():
    transport, seen = _neynar(
        {"/signer/signed_key/": httpx.Response(200, json={"signer_uuid": "new"})}
    )

    async def run() -> None:
        async with apis.http_client(transport) as client:
            await farcaster.register_signer(client, "new", 42, 123, "0xsig")

    asyncio.run(run())
    body = json.loads(seen[0].content)
    assert body == {
        "signer_uuid": "new",
        "app_fid": 42,
        "deadline": 123,
        "signature": "0xsig",
        "sponsor": {"sponsored_by_neynar": True},
    }


def test_composer_check_is_refused_and_drafts_say_api():
    from fastapi.testclient import TestClient

    from autonomedia.content.render import decorate_draft
    from autonomedia.core.database import store_idea
    from autonomedia.core.first_post import checklist
    from autonomedia.web.app import app

    idea_id = store_idea("topic", "A short cast.", ["farcaster"])
    refused = TestClient(app).post(
        f"/api/ideas/{idea_id}/compose", json={"platform": "farcaster"}
    )
    assert refused.status_code == 409
    assert "official API" in refused.json()["detail"]
    row = decorate_draft({"platform": "farcaster", "body": "hi"})
    assert row["transport"] == apis.API
    assert decorate_draft({"platform": "x", "body": "hi"})["transport"] == apis.BROWSER
    composer = next(
        s for s in checklist("farcaster")["steps"] if s["key"] == "composer"
    )
    assert composer["done"] and composer["detail"].startswith("not needed")


def test_the_cached_account_is_a_copy_and_a_check_replaces_it():
    """Audit v2.0 B16: callers cannot change the cache; verify never empties it."""
    transport, seen = _neynar(_base())

    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        async with apis.http_client(transport) as client:
            first = await farcaster.CLIENT.account(client)
            first["username"] = "changed"
            await farcaster.CLIENT.verify(client)
            return first, await farcaster.CLIENT.account(client)

    first, again = asyncio.run(run())
    assert again["username"] == "me" and first is not again
    assert farcaster._account["username"] == "me"
    assert sum(r.url.path.endswith("/signer/") for r in seen) == 2


def test_a_failed_check_keeps_the_cached_account():
    good, _ = _neynar(_base())
    refused, _ = _neynar(_base(**{"/signer/": httpx.Response(401)}))

    async def run() -> None:
        async with apis.http_client(good) as client:
            await farcaster.CLIENT.account(client)
        async with apis.http_client(refused) as client:
            with pytest.raises(apis.AuthError):
                await farcaster.CLIENT.verify(client)

    asyncio.run(run())
    assert farcaster._account["fid"] == 42


# --- images (M34S1) ----------------------------------------------------------------
def _picture():
    import io

    from PIL import Image as PILImage

    out = io.BytesIO()
    PILImage.new("RGB", (60, 40), (9, 9, 9)).save(out, "PNG")
    return apis.Image(out.getvalue(), "image/png", 60, 40, "A box.")


def _blob(request: httpx.Request) -> httpx.Response:
    import hashlib

    digest = hashlib.sha256(request.content).hexdigest()
    return httpx.Response(
        201, json={"url": f"https://blossom.primal.net/{digest}.png", "sha256": digest}
    )


def test_an_image_is_hosted_on_blossom_and_cast_as_an_embed(monkeypatch):
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    cast = httpx.Response(200, json={"cast": {"hash": "0xabc", "text": "hi"}})
    transport, seen = _neynar(_base(**{"/upload": _blob, "/cast/": cast}))
    result = asyncio.run(
        apis.publish(
            "farcaster", "hi", "k-1", image=_picture(), transport_override=transport
        )
    )
    assert result["status"] == PUBLISHED
    upload = next(r for r in seen if r.url.path == "/upload")
    assert upload.url.host == "blossom.primal.net"
    body = json.loads(next(r for r in seen if r.url.path.endswith("/cast/")).content)
    assert body["embeds"] == [{"url": json.loads(_blob(upload).content)["url"]}]


def test_without_a_nostr_key_a_farcaster_image_sends_nothing(monkeypatch):
    from autonomedia.apis import nostr

    monkeypatch.delenv("NOSTR_SECRET_KEY", raising=False)
    monkeypatch.setattr(nostr, "remote_signer", lambda: None)
    transport, seen = _neynar(_base(**{"/cast/": httpx.Response(200, json={})}))
    result = asyncio.run(
        apis.publish(
            "farcaster", "hi", "k-1", image=_picture(), transport_override=transport
        )
    )
    assert result["status"] == FAILED and "connect Nostr" in result["error"]
    assert not any(r.url.path.endswith("/cast/") for r in seen)


def test_a_cast_refused_for_length_or_signer_uploads_no_image(monkeypatch):
    """Audit C7: the checks that cannot pass run before the public upload."""
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    transport, seen = _neynar(_base(**{"/upload": _blob}))
    long = asyncio.run(
        apis.publish(
            "farcaster",
            "ü" * 200,
            "k-1",
            image=_picture(),
            transport_override=transport,
        )
    )
    assert long["status"] == FAILED and "320" in long["error"]
    pending = httpx.Response(200, json={"status": "pending_approval", "fid": None})
    transport2, seen2 = _neynar(_base(**{"/signer/": pending, "/upload": _blob}))
    unsigned = asyncio.run(
        apis.publish(
            "farcaster", "hi", "k-1", image=_picture(), transport_override=transport2
        )
    )
    assert unsigned["status"] == NEEDS_AUTH
    assert not any(r.url.path == "/upload" for r in seen + seen2)


def test_a_refused_cast_after_the_upload_records_the_blob_url_and_hash(monkeypatch):
    """Audit C7: the attempt's error names the image left public on Blossom."""
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    refused = httpx.Response(400, json={"message": "embed not allowed"})
    transport, seen = _neynar(_base(**{"/upload": _blob, "/cast/": refused}))
    result = asyncio.run(
        apis.publish(
            "farcaster", "hi", "k-1", image=_picture(), transport_override=transport
        )
    )
    upload = next(r for r in seen if r.url.path == "/upload")
    blob = json.loads(_blob(upload).content)
    assert result["status"] == FAILED
    assert blob["url"] in result["error"] and blob["sha256"] in result["error"]
    assert "embed not allowed" in result["error"]
