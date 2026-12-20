"""Nostr: keys, signed events, relays, numbers and inbox.

Relays are fakes (``nostr.open_relay`` is replaced): nothing reaches the network.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from autonomedia import apis
from autonomedia.apis import nostr
from autonomedia.core.database import init_db
from autonomedia.core.status import FAILED, NEEDS_AUTH, NEEDS_REVIEW, PUBLISHED
from autonomedia.platforms.nostr.task_handler import NostrHandler

# NIP-19's published examples.
NIP19_PUB = "7e7e9c42a91bfef19fa929e5fda1b72e0ebc1a4c1141673e2794234d86addf4e"
NIP19_NPUB = "npub10elfcs4fr0l0r8af98jlmgdh9c8tcxjvz9qkw038js35mp4dma8qzvjptg"
NIP19_SEC = "67dea2ed018072d675f5415ecfaed7d2597555e202d85b3d65ea4e58d2d92ffa"
NIP19_NSEC = "nsec1vl029mgpspedva04g90vltkh6fvh240zqtv9k0t9af8935ke9laqsnlfe5"
# A throwaway test key: secret 0x...01.
SECRET = bytes(31) + b"\x01"
OTHER = bytes(31) + b"\x02"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    init_db()
    monkeypatch.setattr(apis, "EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setenv("NOSTR_SECRET_KEY", SECRET.hex())
    monkeypatch.setenv("NOSTR_RELAYS", "wss://one.test,wss://two.test")
    monkeypatch.setattr(nostr, "RELAY_TIMEOUT", 0.5)


class FakeSocket:
    """A relay: ``answer`` turns each sent message into the replies to queue."""

    def __init__(self, answer: Callable[[list[Any]], list[list[Any]]]) -> None:
        self.answer = answer
        self.sent: list[list[Any]] = []
        self.queue: asyncio.Queue[str] = asyncio.Queue()

    async def send(self, raw: str) -> None:
        message = json.loads(raw)
        self.sent.append(message)
        for reply in self.answer(message):
            self.queue.put_nowait(json.dumps(reply))

    async def recv(self) -> str:
        return await self.queue.get()


def _relays(monkeypatch, behaviour: dict[str, Any]) -> dict[str, list[FakeSocket]]:
    """Replace ``open_relay``; ``behaviour[url]`` is an answer function or an error."""
    opened: dict[str, list[FakeSocket]] = {}

    @asynccontextmanager
    async def fake(url: str):
        how = behaviour[url]
        if isinstance(how, Exception):
            raise how
        socket = FakeSocket(how)
        opened.setdefault(url, []).append(socket)
        yield socket

    monkeypatch.setattr(nostr, "open_relay", fake)
    return opened


def _ok(accept: bool, message: str = "") -> Callable[[list[Any]], list[list[Any]]]:
    def answer(sent: list[Any]) -> list[list[Any]]:
        if sent[0] == "EVENT":
            return [["OK", sent[1]["id"], accept, message]]
        if sent[0] == "REQ":
            return [["EOSE", sent[1]]]
        return []

    return answer


def _silent(sent: list[Any]) -> list[list[Any]]:
    return []


def _serving(events: list[dict[str, Any]]) -> Callable[[list[Any]], list[list[Any]]]:
    def answer(sent: list[Any]) -> list[list[Any]]:
        if sent[0] == "REQ":
            return [["EVENT", sent[1], e] for e in events] + [["EOSE", sent[1]]]
        return []

    return answer


# Nostr needs no HTTP; a transport that answers 404 keeps the guard happy.
NO_HTTP = httpx.MockTransport(lambda request: httpx.Response(404))


def _publish(text: str = "hello #Nostr relays"):
    return asyncio.run(apis.publish("nostr", text, "k-1", transport_override=NO_HTTP))


# --- keys and signing ------------------------------------------------------------
def test_bech32_matches_nip19():
    assert nostr.npub(NIP19_PUB) == NIP19_NPUB
    assert nostr.bech32_decode(NIP19_NSEC) == ("nsec", bytes.fromhex(NIP19_SEC))
    with pytest.raises(ValueError):
        nostr.bech32_decode(NIP19_NSEC[:-1] + "q")  # broken checksum


def test_an_nsec_and_hex_key_give_the_same_account(monkeypatch):
    monkeypatch.setenv("NOSTR_SECRET_KEY", NIP19_NSEC)
    from_nsec = nostr.secret_key()
    monkeypatch.setenv("NOSTR_SECRET_KEY", NIP19_SEC)
    assert nostr.secret_key() == from_nsec


@pytest.mark.parametrize("bad", ["npub1xyz", "zz", "ab" * 31, NIP19_NPUB])
def test_a_bad_key_needs_auth(monkeypatch, bad):
    monkeypatch.setenv("NOSTR_SECRET_KEY", bad)
    with pytest.raises(apis.AuthError):
        nostr.secret_key()


def test_signed_events_verify_and_carry_hashtags():
    event = nostr.sign_event(SECRET, "Ship it #Darkwire #nostr #darkwire", created_at=1)
    assert nostr.verify_event(event)
    assert event["tags"] == [["t", "darkwire"], ["t", "nostr"]]
    assert event["pubkey"] == nostr.public_key(SECRET)
    tampered = {**event, "content": "changed"}
    assert not nostr.verify_event(tampered)


def test_handler_cuts_to_1000_and_refuses_compose():
    handler = NostrHandler("/tmp/unused")
    out = handler.format_post("word " * 400, ["#tag"], "https://ex.com")
    assert len(out) <= 1000 and out.endswith("... #tag https://ex.com")
    with pytest.raises(ValueError, match="relays"):
        asyncio.run(handler.compose("x"))
    assert apis.uses_api("nostr")


# --- publish ---------------------------------------------------------------------
def test_one_accepting_relay_publishes(monkeypatch):
    opened = _relays(
        monkeypatch,
        {"wss://one.test": _ok(True), "wss://two.test": _ok(False, "blocked")},
    )
    result = _publish()
    assert result["status"] == PUBLISHED
    assert result["url"].startswith("https://njump.me/note1")
    event = opened["wss://one.test"][0].sent[0][1]
    assert nostr.verify_event(event) and event["content"] == "hello #Nostr relays"
    assert result["external_id"] == event["id"]


def test_every_relay_refusing_failed(monkeypatch):
    _relays(
        monkeypatch,
        {"wss://one.test": _ok(False, "pow"), "wss://two.test": _ok(False, "paid")},
    )
    result = _publish()
    assert result["status"] == FAILED
    assert "every relay refused" in result["error"] and "paid" in result["error"]


def test_no_relay_reachable_failed_nothing_sent(monkeypatch):
    _relays(
        monkeypatch,
        {"wss://one.test": OSError("down"), "wss://two.test": OSError("down")},
    )
    result = _publish()
    assert result["status"] == FAILED and "nothing was sent" in result["error"]


def test_sent_but_unconfirmed_needs_review(monkeypatch):
    _relays(monkeypatch, {"wss://one.test": _silent, "wss://two.test": OSError("x")})
    result = _publish()
    assert result["status"] == NEEDS_REVIEW
    assert "note1" in result["error"]


def test_a_relay_dropping_after_the_send_needs_review(monkeypatch):
    """Audit v2.0 A2: the event went out, so the note may exist."""

    class Dropping(FakeSocket):
        async def recv(self) -> str:
            raise ConnectionResetError("relay went away")

    @asynccontextmanager
    async def fake(url: str):
        if url == "wss://two.test":
            raise OSError("down")
        yield Dropping(_silent)

    monkeypatch.setattr(nostr, "open_relay", fake)
    result = _publish()
    assert result["status"] == NEEDS_REVIEW
    assert "nothing was sent" not in result["error"] and "note1" in result["error"]


def test_missing_key_needs_auth(monkeypatch):
    monkeypatch.delenv("NOSTR_SECRET_KEY")
    assert _publish()["status"] == NEEDS_AUTH


# --- check, numbers, inbox -------------------------------------------------------
def test_check_names_the_account_from_its_profile(monkeypatch):
    profile = nostr.sign_event(
        SECRET, json.dumps({"name": "bparlan"}), kind=0, tags=[], created_at=5
    )
    _relays(
        monkeypatch,
        {"wss://one.test": _serving([profile]), "wss://two.test": OSError("x")},
    )
    result = asyncio.run(apis.probe("nostr", transport_override=NO_HTTP))
    assert result["live"] is True and result["handle"].startswith("@bparlan (npub1")


def test_check_with_no_relay_is_unclear(monkeypatch):
    _relays(
        monkeypatch, {"wss://one.test": OSError("x"), "wss://two.test": OSError("x")}
    )
    assert asyncio.run(apis.probe("nostr", transport_override=NO_HTTP))["live"] is None


def test_numbers_count_reactions_reposts_replies_quotes(monkeypatch):
    mine = nostr.sign_event(SECRET, "my note", created_at=10)
    other = nostr.public_key(OTHER)
    ref = mine["id"]
    events = [
        nostr.sign_event(OTHER, "+", kind=7, tags=[["e", ref], ["p", mine["pubkey"]]]),
        nostr.sign_event(OTHER, "-", kind=7, tags=[["e", ref]]),  # a downvote
        nostr.sign_event(OTHER, "", kind=6, tags=[["e", ref]]),
        nostr.sign_event(OTHER, "agree", tags=[["e", ref, "", "reply"]]),
        nostr.sign_event(OTHER, "look", tags=[["q", ref]]),
        nostr.sign_event(SECRET, "my own reply", tags=[["e", ref, "", "reply"]]),
        {
            **nostr.sign_event(OTHER, "forged", kind=7, tags=[["e", ref]]),
            "sig": "00" * 64,
        },
    ]
    assert other != mine["pubkey"]
    _relays(
        monkeypatch,
        {"wss://one.test": _serving(events), "wss://two.test": _serving(events[:2])},
    )

    async def run() -> Any:
        return await nostr.CLIENT.metrics(None, [ref])  # type: ignore[arg-type]

    numbers = asyncio.run(run())[ref]
    assert numbers == {
        "likes": 1,
        "reposts": 1,
        "replies": 1,
        "quotes": 1,
        "views": None,
    }


def test_inbox_sorts_replies_quotes_and_mentions(monkeypatch):
    me = nostr.public_key(SECRET)
    mine = nostr.sign_event(SECRET, "my note", created_at=10)
    reply = nostr.sign_event(
        OTHER, "nice", tags=[["e", mine["id"], "", "reply"], ["p", me]], created_at=20
    )
    quote = nostr.sign_event(OTHER, "see", tags=[["q", mine["id"]], ["p", me]])
    mention = nostr.sign_event(OTHER, "hey you", tags=[["p", me]])
    own = nostr.sign_event(SECRET, "self", tags=[["p", me]])
    profile = nostr.sign_event(
        OTHER, json.dumps({"display_name": "Ann"}), kind=0, tags=[], created_at=1
    )

    def answer(sent: list[Any]) -> list[list[Any]]:
        if sent[0] != "REQ":
            return []
        wanted = sent[2]
        pool = [profile] if wanted.get("kinds") == [0] else [reply, quote, mention, own]
        return [["EVENT", sent[1], e] for e in pool] + [["EOSE", sent[1]]]

    _relays(monkeypatch, {"wss://one.test": answer, "wss://two.test": OSError("x")})

    async def run() -> Any:
        return await nostr.CLIENT.inbox(None, [mine["id"]])  # type: ignore[arg-type]

    items = {i.external_id: i for i in asyncio.run(run())}
    assert set(items) == {reply["id"], quote["id"], mention["id"]}
    assert items[reply["id"]].kind == "reply"
    assert items[reply["id"]].parent_id == mine["id"]
    assert items[reply["id"]].author == "@Ann"
    assert items[reply["id"]].published_at.startswith("1970-01-01T00:00:20")
    assert items[quote["id"]].kind == "quote"
    assert items[mention["id"]].kind == "mention"
    assert items[mention["id"]].url.startswith("https://njump.me/note1")


def test_tests_cannot_reach_a_real_relay():
    from autonomedia.core.config import settings

    with pytest.raises(RuntimeError, match="real Nostr relay"):
        nostr.open_relay(nostr.relays()[0])
    assert settings.nostr_relays == "wss://one.test,wss://two.test"


# --- images (M34S1) ----------------------------------------------------------------
def _picture(alt: str = "A dark box."):
    import io

    from PIL import Image as PILImage

    out = io.BytesIO()
    PILImage.new("RGB", (60, 40), (5, 5, 5)).save(out, "PNG")
    return apis.Image(out.getvalue(), "image/png", 60, 40, alt)


def _blossom(status: int = 201):
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 201:
            return httpx.Response(status)
        import hashlib

        digest = hashlib.sha256(request.content).hexdigest()
        return httpx.Response(
            201,
            json={"url": f"https://blossom.primal.net/{digest}.png", "sha256": digest},
        )

    return httpx.MockTransport(route), seen


def test_an_image_is_hosted_on_blossom_and_named_by_url_and_imeta(monkeypatch):
    opened = _relays(
        monkeypatch, {"wss://one.test": _ok(True), "wss://two.test": _ok(True)}
    )
    transport, seen = _blossom()
    picture = _picture()
    result = asyncio.run(
        apis.publish(
            "nostr", "hello #Nostr", "k-1", image=picture, transport_override=transport
        )
    )
    assert result["status"] == PUBLISHED
    assert seen[0].content == picture.data  # small PNG: unchanged
    event = opened["wss://one.test"][0].sent[0][1]
    assert nostr.verify_event(event)
    url = event["content"].rsplit("\n", 1)[-1]
    assert event["content"].startswith("hello #Nostr\n\nhttps://blossom.primal.net/")
    imeta = next(tag for tag in event["tags"] if tag[0] == "imeta")
    assert imeta[1] == f"url {url}"
    assert "m image/png" in imeta and "dim 60x40" in imeta
    assert "alt A dark box." in imeta
    assert ["t", "nostr"] in event["tags"]


def test_a_failed_blossom_upload_sends_no_note(monkeypatch):
    opened = _relays(
        monkeypatch, {"wss://one.test": _ok(True), "wss://two.test": _ok(True)}
    )
    transport, _ = _blossom(status=503)
    result = asyncio.run(
        apis.publish(
            "nostr", "hello", "k-1", image=_picture(), transport_override=transport
        )
    )
    assert result["status"] == FAILED and "nothing was sent" in result["error"]
    assert not opened
