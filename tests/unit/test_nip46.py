"""M28S2: NIP-46 remote signing against a simulated signer app (no network)."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from autonomedia.actions import ActionError
from autonomedia.apis import nip44, nip46, nostr
from autonomedia.connect import flows
from autonomedia.core.database import close_connection, init_db

SIGNER_SECRET = bytes(31) + b"\x07"  # the bunker's own key
USER_SECRET = bytes(31) + b"\x09"  # the operator's key, kept in the app
SIGNER_PUB = nostr.public_key(SIGNER_SECRET)
USER_PUB = nostr.public_key(USER_SECRET)
RELAY = "wss://relay.test"


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "nip46.db"))
    monkeypatch.delenv("NOSTR_SECRET_KEY", raising=False)
    monkeypatch.setenv("NOSTR_RELAYS", RELAY)
    init_db()
    try:
        yield
    finally:
        close_connection()


class SignerApp:
    """A relay with a signer app behind it: answers NIP-46 requests."""

    def __init__(self, *, secret: str = "", refuse: set[str] | None = None) -> None:
        self.secret = secret
        self.refuse = refuse or set()
        self.published: list[dict[str, Any]] = []
        self.methods: list[str] = []
        self.scan: tuple[str, str] | None = None  # (client pubkey, secret)

    def opener(self):
        app = self

        @asynccontextmanager
        async def open_relay(url: str):
            yield _Socket(app)

        return open_relay


class _Socket:
    def __init__(self, app: SignerApp) -> None:
        self.app = app
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.sub = ""

    def _reply(self, client_pub: str, body: dict[str, Any]) -> None:
        conv = nip44.conversation_key(SIGNER_SECRET, bytes.fromhex(client_pub))
        event = nostr.sign_event(
            SIGNER_SECRET,
            nip44.encrypt(json.dumps(body), conv),
            kind=nip46.KIND,
            tags=[["p", client_pub]],
        )
        self.queue.put_nowait(json.dumps(["EVENT", self.sub, event]))

    async def send(self, raw: str) -> None:
        message = json.loads(raw)
        if message[0] == "REQ":
            self.sub = message[1]
            if self.app.scan is not None:  # the app scanned nostrconnect://
                client_pub, secret = self.app.scan
                self._reply(client_pub, {"id": "scan", "result": secret})
            return
        event = message[1]
        if event["kind"] == 1:
            self.app.published.append(event)
            self.queue.put_nowait(json.dumps(["OK", event["id"], True, ""]))
            return
        conv = nip44.conversation_key(SIGNER_SECRET, bytes.fromhex(event["pubkey"]))
        request = json.loads(nip44.decrypt(event["content"], conv))
        method = request["method"]
        self.app.methods.append(method)
        if method in self.app.refuse:
            self._reply(event["pubkey"], {"id": request["id"], "error": "denied"})
            return
        if method == "connect":
            ok = not self.app.secret or request["params"][1] == self.app.secret
            body = (
                {"id": request["id"], "result": "ack"}
                if ok
                else {"id": request["id"], "error": "bad secret"}
            )
        elif method == "get_public_key":
            body = {"id": request["id"], "result": USER_PUB}
        elif method == "sign_event":
            template = json.loads(request["params"][0])
            signed = nostr.sign_event(
                USER_SECRET,
                template["content"],
                kind=template["kind"],
                tags=template["tags"],
                created_at=template["created_at"],
            )
            body = {"id": request["id"], "result": json.dumps(signed)}
        else:
            body = {"id": request["id"], "error": "unknown method"}
        self._reply(event["pubkey"], body)

    async def recv(self) -> str:
        return await self.queue.get()


def _bunker(secret: str = "s3cret") -> str:
    return f"bunker://{SIGNER_PUB}?relay={RELAY}&secret={secret}"


def test_bunker_uris_are_parsed_and_checked():
    assert nip46.parse_bunker(_bunker()) == (SIGNER_PUB, [RELAY], "s3cret")
    for bad in ("bunker://nothex?relay=wss://r", f"bunker://{SIGNER_PUB}", "https://x"):
        with pytest.raises(ValueError):
            nip46.parse_bunker(bad)


def test_connect_with_a_bunker_then_publish_through_the_app(db, monkeypatch):
    app = SignerApp(secret="s3cret")
    monkeypatch.setattr(nostr, "open_relay", app.opener())

    step = asyncio.run(flows.start("nostr", "bunker", {"bunker": _bunker()}))
    assert step["step"] == flows.APPROVE_IN_APP
    done = asyncio.run(flows.finish(step["flow_id"], {}))

    assert done["connected"] is True
    assert app.methods == ["connect", "get_public_key"]
    assert nostr.own_pubkey() == USER_PUB
    assert nostr.CLIENT.missing() is None  # no NOSTR_SECRET_KEY needed

    posted = asyncio.run(
        nostr.CLIENT.publish(None, "hello from a bunker #darkwire", "k")
    )

    [note] = app.published
    assert note["pubkey"] == USER_PUB and nostr.verify_event(note)
    assert ["t", "darkwire"] in note["tags"]
    assert posted.external_id == note["id"]


def test_a_wrong_bunker_secret_stores_nothing(db, monkeypatch):
    app = SignerApp(secret="right")
    monkeypatch.setattr(nostr, "open_relay", app.opener())

    step = asyncio.run(flows.start("nostr", "bunker", {"bunker": _bunker("wrong")}))
    with pytest.raises(ActionError, match="refused connect"):
        asyncio.run(flows.finish(step["flow_id"], {}))
    assert nostr.remote_signer() is None


def test_nostrconnect_qr_is_scanned_by_the_app(db, monkeypatch):
    app = SignerApp()
    monkeypatch.setattr(nostr, "open_relay", app.opener())

    step = asyncio.run(flows.start("nostr", "nostrconnect", {}))
    assert step["step"] == flows.SCAN_QR and step["qr_svg"].startswith("<svg")
    parsed = urlparse(step["uri"])
    query = parse_qs(parsed.query)
    assert parsed.scheme == "nostrconnect" and query["relay"] == [RELAY]
    app.scan = (parsed.netloc, query["secret"][0])  # what the app reads

    done = asyncio.run(flows.finish(step["flow_id"], {}))

    assert done["connected"] is True
    assert nostr.remote_signer().remote_pubkey == SIGNER_PUB


def test_a_refused_signature_is_nothing_sent(db, monkeypatch):
    from autonomedia.apis import NotSent

    app = SignerApp()
    monkeypatch.setattr(nostr, "open_relay", app.opener())
    signer = nip46.RemoteSigner(
        client_secret=nip46.new_client_secret(),
        remote_pubkey=SIGNER_PUB,
        relays=[RELAY],
        user_pubkey=USER_PUB,
    )
    nostr.save_remote_signer(signer)
    app.refuse = {"sign_event"}

    with pytest.raises(NotSent):
        asyncio.run(nostr.CLIENT.publish(None, "never posted", "k"))
    assert app.published == []


def test_a_signature_for_other_text_is_refused(db, monkeypatch):
    app = SignerApp()
    monkeypatch.setattr(nostr, "open_relay", app.opener())
    signer = nip46.RemoteSigner(
        client_secret=nip46.new_client_secret(),
        remote_pubkey=SIGNER_PUB,
        relays=[RELAY],
        user_pubkey=USER_PUB,
    )
    tampered = {"kind": 1, "content": "original", "tags": [], "created_at": 1}

    original_send = _Socket.send

    async def swap(self, raw):  # the app signs something else
        message = json.loads(raw)
        if message[0] == "EVENT" and message[1]["kind"] == nip46.KIND:
            conv = nip44.conversation_key(
                SIGNER_SECRET, bytes.fromhex(message[1]["pubkey"])
            )
            request = json.loads(nip44.decrypt(message[1]["content"], conv))
            if request["method"] == "sign_event":
                other = nostr.sign_event(USER_SECRET, "something else", created_at=1)
                self._reply(
                    message[1]["pubkey"],
                    {"id": request["id"], "result": json.dumps(other)},
                )
                return
        await original_send(self, raw)

    monkeypatch.setattr(_Socket, "send", swap)
    with pytest.raises(nip46.Nip46Error, match="does not match"):
        asyncio.run(nip46.sign(signer, tampered))


def test_an_env_key_wins_over_the_remote_signer(db, monkeypatch):
    signer = nip46.RemoteSigner(
        client_secret=nip46.new_client_secret(),
        remote_pubkey=SIGNER_PUB,
        relays=[RELAY],
        user_pubkey=USER_PUB,
    )
    nostr.save_remote_signer(signer)
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x05").hex())
    assert nostr.remote_signer() is None
    assert nostr.own_pubkey() == nostr.public_key(bytes(31) + b"\x05")


def test_a_silent_signer_times_out(db, monkeypatch):
    @asynccontextmanager
    async def silent(url):
        class Quiet:
            async def send(self, raw):
                return None

            async def recv(self):
                await asyncio.sleep(10)

        yield Quiet()

    monkeypatch.setattr(nostr, "open_relay", silent)
    signer = nip46.RemoteSigner(
        client_secret=nip46.new_client_secret(),
        remote_pubkey=SIGNER_PUB,
        relays=[RELAY],
    )
    with pytest.raises(nip46.Nip46Error, match="did not answer"):
        asyncio.run(nip46.rpc(signer, "ping", [], wait_seconds=0.2))


def test_a_relay_refusing_the_request_falls_through_to_the_next(db, monkeypatch):
    # Audit v3.0 B7: OK false for the sent request ends that relay at once,
    # and the next relay carries the request.
    app = SignerApp()
    tried: list[str] = []

    class Refusing:
        async def send(self, raw):
            message = json.loads(raw)
            if message[0] == "EVENT":
                self.queued = json.dumps(
                    ["OK", message[1]["id"], False, "auth-required: sign in first"]
                )

        async def recv(self):
            await asyncio.sleep(0)
            return getattr(self, "queued", json.dumps(["NOTICE", "hi"]))

    @asynccontextmanager
    async def opener(url):
        tried.append(url)
        if url == "wss://refuses.test":
            yield Refusing()
        else:
            yield _Socket(app)

    monkeypatch.setattr(nostr, "open_relay", opener)
    signer = nip46.RemoteSigner(
        client_secret=nip46.new_client_secret(),
        remote_pubkey=SIGNER_PUB,
        relays=["wss://refuses.test", RELAY],
    )

    result = asyncio.run(nip46.rpc(signer, "get_public_key", [], wait_seconds=5))

    assert result == USER_PUB
    assert tried == ["wss://refuses.test", RELAY]


def test_every_relay_refusing_names_the_reason(db, monkeypatch):
    class Refusing:
        async def send(self, raw):
            message = json.loads(raw)
            if message[0] == "EVENT":
                self.queued = json.dumps(["OK", message[1]["id"], False, "blocked"])

        async def recv(self):
            await asyncio.sleep(0)
            return getattr(self, "queued", json.dumps(["EOSE", "x"]))

    @asynccontextmanager
    async def opener(url):
        yield Refusing()

    monkeypatch.setattr(nostr, "open_relay", opener)
    signer = nip46.RemoteSigner(
        client_secret=nip46.new_client_secret(),
        remote_pubkey=SIGNER_PUB,
        relays=[RELAY],
    )
    with pytest.raises(nip46.Nip46Error, match="refused \\(blocked\\)"):
        asyncio.run(nip46.rpc(signer, "ping", [], wait_seconds=5))
