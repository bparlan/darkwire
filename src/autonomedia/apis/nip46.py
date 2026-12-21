"""NIP-46 remote signing: Darkwire asks the operator's signer app to sign (M28S2).

The operator's key stays in their signer app (a "bunker": nsec.app, Amber,
nsecBunker, ...). Darkwire holds only a disposable *client* key. Requests and
answers are kind 24133 events, NIP-44 encrypted between the client key and the
signer's key, sent over relays. Those events are ephemeral (relays need not
keep them), so Darkwire always subscribes before it sends and waits for the
answer on the same connection.

Two ways to connect:
- ``bunker://<signer-pubkey>?relay=wss://...&secret=...``: the signer app shows
  this; Darkwire sends ``connect``.
- ``nostrconnect://<client-pubkey>?relay=...&secret=...``: Darkwire shows it
  (as a QR code); the signer app scans it and answers with the secret.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from autonomedia.apis import nip44

KIND = 24133
#: How long to wait for the operator to approve in the signer app.
APPROVAL_WAIT_SECONDS = 120
#: How long a signing request may take (the app may ask the operator).
SIGN_WAIT_SECONDS = 60
#: Look back this far when subscribing, to tolerate clock skew.
SINCE_SKEW_SECONDS = 10
#: What Darkwire asks the signer to allow: signing kind 1 notes.
PERMS = "sign_event:1"
CLIENT_NAME = "Darkwire"


class Nip46Error(RuntimeError):
    """The signer refused, answered nonsense, or did not answer in time."""


class AuthChallenge(Nip46Error):
    """The signer wants the operator to approve at a URL first."""

    def __init__(self, url: str) -> None:
        super().__init__(f"approve Darkwire in your signer first: {url}")
        self.url = url


@dataclass
class RemoteSigner:
    """A connection to the operator's signer app."""

    client_secret: bytes
    remote_pubkey: str
    relays: list[str]
    user_pubkey: str = ""
    secret: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def client_pubkey(self) -> str:
        from autonomedia.apis.nostr import public_key

        return public_key(self.client_secret)

    def as_store(self) -> dict[str, Any]:
        """What ``runtime/api_tokens/nostr.json`` keeps (0600)."""
        return {
            "client_secret": self.client_secret.hex(),
            "remote_pubkey": self.remote_pubkey,
            "relays": self.relays,
            "user_pubkey": self.user_pubkey,
        }

    @classmethod
    def from_store(cls, data: dict[str, Any]) -> RemoteSigner:
        """The signer from a stored record; ``Nip46Error`` if incomplete."""
        try:
            return cls(
                client_secret=bytes.fromhex(str(data["client_secret"])),
                remote_pubkey=str(data["remote_pubkey"]),
                relays=[str(r) for r in data["relays"]],
                user_pubkey=str(data.get("user_pubkey") or ""),
            )
        except (KeyError, ValueError, TypeError):
            raise Nip46Error("the stored remote signer is incomplete") from None


def new_client_secret() -> bytes:
    """A fresh, valid secp256k1 secret key for the disposable client key."""
    from coincurve import PrivateKey

    return PrivateKey(os.urandom(32)).secret


def _is_pubkey(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdef" for c in value.lower())


def parse_bunker(uri: str) -> tuple[str, list[str], str]:
    """``(signer pubkey, relays, secret)`` from a ``bunker://`` URI."""
    parsed = urlparse(uri.strip())
    pubkey = (parsed.netloc or parsed.path.lstrip("/")).lower()
    if parsed.scheme != "bunker" or not _is_pubkey(pubkey):
        raise ValueError("that is not a bunker:// address with a hex public key")
    query = parse_qs(parsed.query)
    relays = [r for r in query.get("relay", []) if r.startswith("wss://")]
    if not relays:
        raise ValueError("the bunker address names no wss:// relay")
    return pubkey, relays, (query.get("secret") or [""])[0]


def nostrconnect_uri(client_pubkey: str, relays: list[str], secret: str) -> str:
    """The ``nostrconnect://`` URI a signer app scans."""
    parts = [f"relay={quote(r, safe='')}" for r in relays]
    parts += [
        f"secret={quote(secret, safe='')}",
        f"perms={quote(PERMS, safe='')}",
        f"name={quote(CLIENT_NAME, safe='')}",
    ]
    return f"nostrconnect://{client_pubkey}?" + "&".join(parts)


def _request_event(
    signer: RemoteSigner, request_id: str, method: str, params: list[str]
) -> dict[str, Any]:
    from autonomedia.apis.nostr import sign_event

    conv = nip44.conversation_key(
        signer.client_secret, bytes.fromhex(signer.remote_pubkey)
    )
    body = json.dumps({"id": request_id, "method": method, "params": params})
    return sign_event(
        signer.client_secret,
        nip44.encrypt(body, conv),
        kind=KIND,
        tags=[["p", signer.remote_pubkey]],
    )


def _answer(
    event: dict[str, Any], client_secret: bytes, sender: str | None
) -> dict[str, Any] | None:
    """The decrypted answer in ``event``, or ``None`` if it is not for us."""
    from autonomedia.apis.nostr import verify_event

    if event.get("kind") != KIND or not verify_event(event):
        return None
    author = str(event.get("pubkey") or "")
    if sender is not None and author != sender:
        return None
    try:
        conv = nip44.conversation_key(client_secret, bytes.fromhex(author))
        answer = json.loads(nip44.decrypt(str(event.get("content") or ""), conv))
    except (ValueError, nip44.Nip44Error):
        return None
    if not isinstance(answer, dict):
        return None
    return {**answer, "_from": author}


#: Longest part of a relay's refusal reason kept in an error message.
REFUSAL_MAX_CHARS = 120


class _RelayRefused(Exception):
    """A relay answered ``OK false`` for the request it was sent."""


def _check_ok(message: list[Any], send: dict[str, Any] | None) -> None:
    """Raise ``_RelayRefused`` when ``message`` refuses the event sent.

    NIP-01: ``["OK", <event id>, false, "<prefix>: <reason>"]``, for example
    ``auth-required`` or ``rate-limited``. Waiting for an answer the signer will
    never see would end in a full timeout (audit v3.0 B7).
    """
    if (
        send is not None
        and len(message) >= 3
        and message[0] == "OK"
        and message[1] == send.get("id")
        and message[2] is False
    ):
        reason = str(message[3] if len(message) > 3 else "") or "no reason given"
        raise _RelayRefused(reason[:REFUSAL_MAX_CHARS])


async def _listen(
    relays: list[str],
    client_secret: bytes,
    *,
    sender: str | None,
    accept: Any,
    wait_seconds: float,
    send: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Subscribe on the first relay that opens, send ``send``, wait for ``accept``."""
    from autonomedia.apis import nostr

    client_pubkey = nostr.public_key(client_secret)
    flt: dict[str, Any] = {
        "kinds": [KIND],
        "#p": [client_pubkey],
        "since": int(time.time()) - SINCE_SKEW_SECONDS,
    }
    if sender is not None:
        flt["authors"] = [sender]
    errors: list[str] = []
    for url in relays:
        sub = uuid.uuid4().hex[:12]
        try:
            async with nostr.open_relay(url) as socket:
                await socket.send(json.dumps(["REQ", sub, flt]))
                if send is not None:
                    await socket.send(json.dumps(["EVENT", send]))
                async with asyncio.timeout(wait_seconds):
                    while True:
                        message = json.loads(await socket.recv())
                        if not isinstance(message, list):
                            continue
                        _check_ok(message, send)
                        if message[:2] != ["EVENT", sub] or not isinstance(
                            message[2], dict
                        ):
                            continue
                        answer = _answer(message[2], client_secret, sender)
                        if answer is not None and accept(answer):
                            return answer
        except TimeoutError:
            raise Nip46Error(
                f"the signer did not answer within {wait_seconds:.0f} s"
            ) from None
        except _RelayRefused as exc:  # this relay will not carry it: next one
            errors.append(f"{url}: refused ({exc})")
            continue
        except Nip46Error:
            raise
        except Exception as exc:  # noqa: BLE001 - try the next relay
            errors.append(f"{url}: {type(exc).__name__}")
            continue
    raise Nip46Error("no relay carried the request: " + "; ".join(errors))


async def rpc(
    signer: RemoteSigner,
    method: str,
    params: list[str],
    *,
    wait_seconds: float = SIGN_WAIT_SECONDS,
) -> str:
    """Send one request to the signer and return its ``result``."""
    request_id = uuid.uuid4().hex
    event = _request_event(signer, request_id, method, params)
    answer = await _listen(
        signer.relays,
        signer.client_secret,
        sender=signer.remote_pubkey,
        accept=lambda a: a.get("id") == request_id,
        wait_seconds=wait_seconds,
        send=event,
    )
    if answer.get("result") == "auth_url":
        raise AuthChallenge(str(answer.get("error") or ""))
    if answer.get("error"):
        raise Nip46Error(f"the signer refused {method}: {answer['error']}")
    return str(answer.get("result") or "")


async def connect_bunker(signer: RemoteSigner) -> str:
    """``connect`` with the bunker's secret, then ``get_public_key``."""
    result = await rpc(
        signer,
        "connect",
        [signer.remote_pubkey, signer.secret, PERMS],
        wait_seconds=APPROVAL_WAIT_SECONDS,
    )
    if result not in ("ack", signer.secret) or not result:
        raise Nip46Error("the signer did not accept the connection")
    return await _user_pubkey(signer)


async def await_nostrconnect(signer: RemoteSigner) -> str:
    """Wait for a signer app to scan the ``nostrconnect://`` URI; return the user."""
    answer = await _listen(
        signer.relays,
        signer.client_secret,
        sender=None,
        accept=lambda a: bool(signer.secret) and a.get("result") == signer.secret,
        wait_seconds=APPROVAL_WAIT_SECONDS,
    )
    signer.remote_pubkey = str(answer["_from"])
    return await _user_pubkey(signer)


async def _user_pubkey(signer: RemoteSigner) -> str:
    pubkey = (await rpc(signer, "get_public_key", [])).lower()
    if not _is_pubkey(pubkey):
        raise Nip46Error("the signer returned no public key")
    signer.user_pubkey = pubkey
    return pubkey


async def sign(signer: RemoteSigner, template: dict[str, Any]) -> dict[str, Any]:
    """Have the signer sign ``template`` (kind, content, tags, created_at)."""
    from autonomedia.apis.nostr import verify_event

    raw = await rpc(signer, "sign_event", [json.dumps(template)])
    try:
        event = json.loads(raw)
    except ValueError:
        raise Nip46Error("the signer returned no event") from None
    if (
        not isinstance(event, dict)
        or not verify_event(event)
        or event.get("pubkey") != signer.user_pubkey
        or event.get("content") != template["content"]
        or event.get("kind") != template["kind"]
    ):
        raise Nip46Error("the signer returned an event that does not match the note")
    return event
