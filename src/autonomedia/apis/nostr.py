"""Nostr: sign a note with your own key and send it to relays (NIP-01).

There is no company and no API key: a post is an event signed with the
account's secret key (``NOSTR_SECRET_KEY`` in ``.env``, ``nsec1...`` or hex)
and sent to the relays in ``NOSTR_RELAYS``. The key is the identity itself:
it is read from the environment only, never stored, logged or shown.

A note counts as published when at least one relay answers ``OK true``. Every
relay refusing it is ``failed`` (nothing was stored); no relay reachable is
``failed`` too (nothing was sent); sent but unconfirmed is ``needs_review``.
Numbers (reactions, reposts, replies, quotes) and the inbox (notes tagging
the account) are read from the same relays.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import httpx

from autonomedia.apis import (
    ApiError,
    AuthError,
    Image,
    InboxItem,
    Metrics,
    OwnPost,
    Posted,
    metrics_row,
    text_facts,
)
from autonomedia.apis._http import before_send, missing_env
from autonomedia.apis.token_store import read_private_json, write_private_json
from autonomedia.core.config import settings

#: Reactions, reposts and replies read per metrics query.
METRICS_EVENT_LIMIT = 500
#: The account's own notes read per history query.
HISTORY_EVENT_LIMIT = 500
#: Seconds to close a relay socket, and the largest message accepted (4 MiB).
RELAY_CLOSE_TIMEOUT = 2
RELAY_MAX_MESSAGE_BYTES = 2**22

DEFAULT_RELAYS = ("wss://relay.damus.io", "wss://nos.lol", "wss://relay.primal.net")
WEB = "https://njump.me"
RELAY_TIMEOUT = 10.0
_HASHTAG = re.compile(r"(?<![\w&])#(\w{1,64})")

# --- bech32 (BIP-173), for nsec / npub / note ------------------------------------
_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values: list[int]) -> int:
    generator = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    check = 1
    for value in values:
        top = check >> 25
        check = (check & 0x1FFFFFF) << 5 ^ value
        for i in range(5):
            check ^= generator[i] if (top >> i) & 1 else 0
    return check


def _expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convert(data: bytes | list[int], src: int, dst: int, pad: bool) -> list[int]:
    acc = bits = 0
    out: list[int] = []
    for value in data:
        acc = (acc << src) | value
        bits += src
        while bits >= dst:
            bits -= dst
            out.append((acc >> bits) & ((1 << dst) - 1))
    if pad and bits:
        out.append((acc << (dst - bits)) & ((1 << dst) - 1))
    elif not pad and (bits >= src or (acc << (dst - bits)) & ((1 << dst) - 1)):
        raise ValueError("bad bech32 padding")
    return out


def bech32_encode(hrp: str, data: bytes) -> str:
    """Encode ``data`` as a bech32 string with prefix ``hrp`` (BIP-173)."""
    words = _convert(data, 8, 5, True)
    check = _polymod(_expand(hrp) + words + [0] * 6) ^ 1
    checksum = [(check >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(_CHARSET[w] for w in words + checksum)


def bech32_decode(text: str) -> tuple[str, bytes]:
    """Split a bech32 string into its prefix and data bytes.

    Raises:
        ValueError: the string is not bech32, or its checksum or padding is bad.

    Example:
        >>> bech32_decode(bech32_encode("note", b"ab"))
        ('note', b'ab')
    """
    text = text.strip().lower()
    hrp, _, rest = text.rpartition("1")
    if not hrp or len(rest) < 6 or any(c not in _CHARSET for c in rest):
        raise ValueError("not a bech32 string")
    words = [_CHARSET.index(c) for c in rest]
    if _polymod(_expand(hrp) + words) != 1:
        raise ValueError("bech32 checksum mismatch")
    return hrp, bytes(_convert(words[:-6], 5, 8, False))


def npub(pubkey_hex: str) -> str:
    """A hex public key as an ``npub1...`` string."""
    return bech32_encode("npub", bytes.fromhex(pubkey_hex))


def note_id(event_hex: str) -> str:
    """A hex event id as a ``note1...`` string."""
    return bech32_encode("note", bytes.fromhex(event_hex))


def short_npub(pubkey_hex: str) -> str:
    """The ``npub`` shortened for display: its first 12 and last 4 characters."""
    full = npub(pubkey_hex)
    return f"{full[:12]}…{full[-4:]}"


# --- keys and events -------------------------------------------------------------
def secret_key() -> bytes:
    """The 32-byte secret key from ``NOSTR_SECRET_KEY``; :class:`AuthError` if bad."""
    raw = settings.nostr_secret_key
    try:
        if raw.lower().startswith("nsec1"):
            hrp, data = bech32_decode(raw)
            if hrp != "nsec":
                raise ValueError("not an nsec key")
        else:
            data = bytes.fromhex(raw)
    except ValueError:
        raise AuthError("NOSTR_SECRET_KEY is not a valid nsec or hex key") from None
    if len(data) != 32:
        raise AuthError("NOSTR_SECRET_KEY is not 32 bytes")
    return data


# --- remote signer (NIP-46, M28S2) ---------------------------------------------
def remote_store_path() -> Any:
    """Where the remote signer connection is kept (0600, beside the database)."""
    return settings.db_path.parent / "api_tokens" / "nostr.json"


def remote_signer() -> Any:
    """The stored NIP-46 signer, or ``None`` (``NOSTR_SECRET_KEY`` wins)."""
    from autonomedia.apis import nip46

    if settings.nostr_secret_key:
        return None
    data = read_private_json(remote_store_path())
    if not data.get("remote_pubkey"):
        return None
    try:
        return nip46.RemoteSigner.from_store(data)
    except nip46.Nip46Error:
        return None


def save_remote_signer(signer: Any) -> None:
    """Keep a connected NIP-46 signer (the connect flow calls this)."""
    write_private_json(remote_store_path(), signer.as_store())


def own_pubkey() -> str:
    """The operator's public key: from ``NOSTR_SECRET_KEY``, else the signer's."""
    if settings.nostr_secret_key:
        return public_key(secret_key())
    signer = remote_signer()
    if signer is None or not signer.user_pubkey:
        raise AuthError("no Nostr key: set NOSTR_SECRET_KEY or connect a signer app")
    return str(signer.user_pubkey)


def public_key(secret: bytes) -> str:
    """The x-only public key, in hex, for a 32-byte secret key."""
    from coincurve import PrivateKey

    return PrivateKey(secret).public_key_xonly.format().hex()


def event_id(event: dict[str, Any]) -> str:
    """The NIP-01 event id: SHA-256 of the canonical JSON serialisation, in hex."""
    serial = json.dumps(
        [
            0,
            event["pubkey"],
            event["created_at"],
            event["kind"],
            event["tags"],
            event["content"],
        ],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(serial.encode("utf-8")).hexdigest()


def sign_event(
    secret: bytes,
    content: str,
    *,
    kind: int = 1,
    tags: list[list[str]] | None = None,
    created_at: int | None = None,
) -> dict[str, Any]:
    """A signed NIP-01 event (BIP-340 Schnorr over the event id)."""
    from coincurve import PrivateKey

    event: dict[str, Any] = {
        "pubkey": public_key(secret),
        "created_at": int(created_at if created_at is not None else time.time()),
        "kind": kind,
        "tags": tags if tags is not None else hashtag_tags(content),
        "content": content,
    }
    event["id"] = event_id(event)
    event["sig"] = PrivateKey(secret).sign_schnorr(bytes.fromhex(event["id"])).hex()
    return event


def verify_event(event: dict[str, Any]) -> bool:
    """Whether the event's id matches its content and its signature is valid."""
    from coincurve import PublicKeyXOnly

    if event_id(event) != event.get("id"):
        return False
    try:
        key = PublicKeyXOnly(bytes.fromhex(event["pubkey"]))
        return bool(key.verify(bytes.fromhex(event["sig"]), bytes.fromhex(event["id"])))
    except (ValueError, KeyError):
        return False


def hashtag_tags(content: str) -> list[list[str]]:
    """``t`` tags for the hashtags in ``content``, lower-cased, first seen first."""
    seen: list[str] = []
    for tag in _HASHTAG.findall(content):
        if tag.lower() not in seen:
            seen.append(tag.lower())
    return [["t", tag] for tag in seen]


# --- relays ----------------------------------------------------------------------
def relays() -> list[str]:
    """The relays to use: ``NOSTR_RELAYS`` or the defaults, ``wss://`` URLs only."""
    listed = [r.strip() for r in settings.nostr_relays.split(",") if r.strip()]
    return [r for r in (listed or list(DEFAULT_RELAYS)) if r.startswith("wss://")]


@asynccontextmanager
async def open_relay(url: str) -> AsyncIterator[Any]:
    """A websocket to one relay; tests replace this with a fake."""
    import websockets

    async with websockets.connect(
        url,
        open_timeout=RELAY_TIMEOUT,
        close_timeout=RELAY_CLOSE_TIMEOUT,
        max_size=RELAY_MAX_MESSAGE_BYTES,
    ) as socket:
        yield socket


async def _send_event(url: str, event: dict[str, Any]) -> tuple[str, str]:
    """``(outcome, message)``: accepted, refused, silent or unreachable.

    A failure after the event went out (the relay dropped before its OK, an
    unreadable reply) is ``silent``: the relay may keep the note. Only a
    failure before the send is ``unreachable`` (audit v2.0 A2).
    """
    sent = False
    try:
        async with open_relay(url) as socket:
            sent = True  # from here the relay may have received the event
            await socket.send(json.dumps(["EVENT", event]))
            try:
                async with asyncio.timeout(RELAY_TIMEOUT):
                    while True:
                        reply = json.loads(await socket.recv())
                        if reply[:2] == ["OK", event["id"]]:
                            ok, message = (
                                bool(reply[2]),
                                str(reply[3] if len(reply) > 3 else ""),
                            )
                            return ("accepted" if ok else "refused"), message
            except TimeoutError:
                return "silent", "no OK within the timeout"
    except Exception as exc:  # noqa: BLE001 - websockets' own errors vary
        outcome = "silent" if sent else "unreachable"
        detail = "after sending: " if sent else ""
        return outcome, f"{detail}{type(exc).__name__}: {exc}"


async def _query_relay(
    url: str, filters: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """Events matching ``filters`` until EOSE; ``None`` if the relay failed."""
    sub = uuid.uuid4().hex[:12]
    found: list[dict[str, Any]] = []
    try:
        async with open_relay(url) as socket:
            await socket.send(json.dumps(["REQ", sub, *filters]))
            async with asyncio.timeout(RELAY_TIMEOUT):
                while True:
                    message = json.loads(await socket.recv())
                    if message[:2] == ["EVENT", sub] and isinstance(message[2], dict):
                        found.append(message[2])
                    elif message[:2] in (["EOSE", sub], ["CLOSED", sub]):
                        break
            await socket.send(json.dumps(["CLOSE", sub]))
    except Exception:  # noqa: BLE001 - one bad relay must not stop the others
        return None
    return found


async def query(filters: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Unique, valid events from every relay, and how many relays answered."""
    answers = await asyncio.gather(*(_query_relay(url, filters) for url in relays()))
    events: dict[str, dict[str, Any]] = {}
    answered = 0
    for answer in answers:
        if answer is None:
            continue
        answered += 1
        for event in answer:
            if isinstance(event.get("id"), str) and verify_event(event):
                events.setdefault(event["id"], event)
    return list(events.values()), answered


def _e_refs(event: dict[str, Any]) -> list[str]:
    return [t[1] for t in event.get("tags") or [] if len(t) > 1 and t[0] == "e"]


def _q_refs(event: dict[str, Any]) -> list[str]:
    return [t[1] for t in event.get("tags") or [] if len(t) > 1 and t[0] == "q"]


def _reply_parent(event: dict[str, Any]) -> str | None:
    """NIP-10: the ``reply`` marker, else ``root``, else the last ``e`` tag."""
    tags = [t for t in event.get("tags") or [] if len(t) > 1 and t[0] == "e"]
    for marker in ("reply", "root"):
        for tag in tags:
            if len(tag) > 3 and tag[3] == marker:
                return str(tag[1])
    return str(tags[-1][1]) if tags else None


async def signed_event(
    kind: int, content: str, tags: list[list[str]]
) -> dict[str, Any]:
    """An event signed locally, or by the connected signer app (NIP-46).

    Used for notes and for Blossom upload authorizations (kind 24242, M34).
    Nothing has been sent yet, so any failure is "nothing sent".
    """
    if settings.nostr_secret_key:
        return sign_event(secret_key(), content, kind=kind, tags=tags)
    from autonomedia.apis import nip46

    signer = remote_signer()
    if signer is None:
        raise AuthError("no Nostr key: set NOSTR_SECRET_KEY or connect a signer app")
    template = {
        "kind": kind,
        "content": content,
        "tags": tags,
        "created_at": int(time.time()),
    }
    with before_send("Nostr signer (before sending)"):
        return await nip46.sign(signer, template)


async def _signed_note(
    text: str, extra_tags: list[list[str]] | None = None
) -> dict[str, Any]:
    """A kind 1 note: hashtags become ``t`` tags, plus ``extra_tags``."""
    return await signed_event(1, text, hashtag_tags(text) + list(extra_tags or []))


def has_key() -> bool:
    """Whether a Nostr key can sign: ``NOSTR_SECRET_KEY`` or a connected signer."""
    return bool(settings.nostr_secret_key) or remote_signer() is not None


class NostrClient:
    """Nostr client that signs notes locally and talks to relays over websockets."""

    def missing(self) -> str | None:
        """The missing ``.env`` setting (the secret key), or ``None``."""
        if not settings.nostr_secret_key and remote_signer() is not None:
            return None
        return missing_env(("NOSTR_SECRET_KEY", settings.nostr_secret_key))

    async def verify(self, client: httpx.AsyncClient) -> str:
        """Derive the public key and look up its newest profile (kind 0) on the relays.

        The HTTP client is unused: relays are reached over websockets.

        Returns:
            ``@name (npub1…)`` when a profile has a name, else the short npub.

        Raises:
            AuthError: ``NOSTR_SECRET_KEY`` is not a valid 32-byte key.
            ApiError: no relay answered.
        """
        pubkey = own_pubkey()
        found, answered = await query([{"authors": [pubkey], "kinds": [0], "limit": 1}])
        if not answered:
            raise ApiError("Nostr check: no relay answered", None)
        for event in sorted(found, key=lambda e: e.get("created_at", 0), reverse=True):
            try:
                meta = json.loads(event.get("content") or "{}")
            except ValueError:
                continue
            name = str(meta.get("name") or meta.get("display_name") or "").strip()
            if name:
                return f"@{name} ({short_npub(pubkey)})"
        return short_npub(pubkey)

    async def publish(self, client: httpx.AsyncClient, text: str, key: str) -> Posted:
        """Sign ``text`` as a kind 1 note and send it (see :meth:`_send`)."""
        return await self._send(text, key, await _signed_note(text))

    async def publish_with_image(
        self, client: httpx.AsyncClient, text: str, key: str, image: Image
    ) -> Posted:
        """Host ``image`` on Blossom, then send a note naming it (M34).

        The URL ends the note's content and an ``imeta`` tag (NIP-92) carries
        its type, size, hash and alt text. A failed upload sends nothing.
        """
        from autonomedia.apis import blossom
        from autonomedia.media.fit import fit
        from autonomedia.media.limits import PLATFORM_LIMITS

        with before_send("Nostr image upload (before sending)"):
            fitted = await asyncio.to_thread(fit, image.data, PLATFORM_LIMITS["nostr"])
            blob = await blossom.upload(client, fitted.data, fitted.mime)
            meta = [
                "imeta",
                f"url {blob.url}",
                f"m {blob.mime}",
                f"dim {fitted.width}x{fitted.height}",
                f"x {blob.sha256}",
            ]
            if image.alt.strip():
                meta.append(f"alt {image.alt.strip()}")
            content = f"{text}\n\n{blob.url}"
            event = await _signed_note(content, [meta])
        return await self._send(content, key, event)

    async def _send(self, text: str, key: str, event: dict[str, Any]) -> Posted:
        """Send a signed note to every relay at once.

        Args:
            text: the note content (hashtags were made ``t`` tags when signed).
            key: kept in ``raw`` only; relays have no idempotency key.
            event: the signed note.

        Returns:
            The note, with its event id as ``post_id`` and ``external_id`` and an
            njump.me URL.

        Raises:
            AuthError: ``NOSTR_SECRET_KEY`` is not a valid 32-byte key.
            ApiError: no relay confirmed but some went silent (status ``None``), or
                every relay that answered refused the note (422).
            httpx.ConnectError: no relay was reachable, so nothing was sent.
        """
        urls = relays()
        outcomes = await asyncio.gather(*(_send_event(url, event) for url in urls))
        by_url = dict(zip(urls, outcomes, strict=True))
        accepted = [u for u, (o, _) in by_url.items() if o == "accepted"]
        if not accepted:
            refused = {u: m for u, (o, m) in by_url.items() if o == "refused"}
            silent = [u for u, (o, _) in by_url.items() if o == "silent"]
            if silent:
                raise ApiError(
                    f"Nostr: sent to {', '.join(silent)} but no relay confirmed it; "
                    f"look for note {note_id(event['id'])}",
                    None,
                )
            if refused:
                detail = "; ".join(f"{u}: {m}" for u, m in refused.items())
                raise ApiError(f"Nostr: every relay refused the note ({detail})", 422)
            raise httpx.ConnectError("no Nostr relay was reachable")
        return Posted(
            post_id=event["id"],
            url=f"{WEB}/{note_id(event['id'])}",
            text=event["content"],
            raw={
                "id": event["id"],
                "pubkey": event["pubkey"],
                "created_at": event["created_at"],
                "relays": {u: o for u, (o, _) in by_url.items()},
                "attempt_key": key,
            },
            external_id=event["id"],
        )

    async def fetch(self, client: httpx.AsyncClient, post_id: str) -> str:
        """Read the note's content back from the relays by event id.

        Raises:
            ApiError: no relay returned the note (404).
        """
        found, _ = await query([{"ids": [post_id], "limit": 1}])
        if not found:
            raise ApiError("Nostr read-back: no relay returned the note", 404)
        return str(found[0].get("content") or "")

    async def metrics(
        self, client: httpx.AsyncClient, external_ids: list[str]
    ) -> dict[str, Metrics]:
        """Count other accounts' events that reference each note, from the relays.

        A like is a kind 7 reaction whose content is not ``-``; a repost is kind 6
        or 16; a quote is a kind 1 note with a ``q`` tag; a reply is a kind 1 note
        with an ``e`` tag. Views are ``None``. At most ``METRICS_EVENT_LIMIT``
        events are read per relay.

        Args:
            client: unused; relays are reached over websockets.
            external_ids: the event ids (hex) of the account's notes.

        Returns:
            Metrics for every id asked for, zero where nothing was found.

        Raises:
            AuthError: ``NOSTR_SECRET_KEY`` is not a valid 32-byte key.
            ApiError: no relay answered.
        """
        if not external_ids:
            return {}
        mine = own_pubkey()
        found, answered = await query(
            [{"kinds": [1, 6, 7, 16], "#e": external_ids, "limit": METRICS_EVENT_LIMIT}]
        )
        if not answered:
            raise ApiError("Nostr numbers: no relay answered", None)
        counts = {
            i: {"likes": 0, "reposts": 0, "replies": 0, "quotes": 0}
            for i in external_ids
        }
        for event in found:
            if event.get("pubkey") == mine:
                continue
            kind = event.get("kind")
            refs = [r for r in _e_refs(event) if r in counts]
            quotes = [r for r in _q_refs(event) if r in counts]
            if kind == 7 and refs and event.get("content") != "-":
                counts[refs[-1]]["likes"] += 1
            elif kind in (6, 16) and refs:
                counts[refs[-1]]["reposts"] += 1
            elif kind == 1 and quotes:
                counts[quotes[0]]["quotes"] += 1
            elif kind == 1 and refs:
                parent = _reply_parent(event)
                counts[parent if parent in counts else refs[-1]]["replies"] += 1
        return {i: metrics_row(**c) for i, c in counts.items()}

    async def inbox(
        self, client: httpx.AsyncClient, own_ids: list[str]
    ) -> list[InboxItem]:
        """Notes that tag the account: replies, quotes and mentions."""
        mine = own_pubkey()
        found, answered = await query([{"kinds": [1], "#p": [mine], "limit": 50}])
        if not answered:
            raise ApiError("Nostr inbox: no relay answered", None)
        notes = [e for e in found if e.get("pubkey") != mine]
        names = await _names({e["pubkey"] for e in notes})
        items: list[InboxItem] = []
        for event in notes:
            quoted = _q_refs(event)
            parent = _reply_parent(event)
            if quoted:
                kind, parent_id = "quote", quoted[0]
            elif parent:
                kind, parent_id = "reply", parent
            else:
                kind, parent_id = "mention", None
            author = str(event["pubkey"])
            items.append(
                InboxItem(
                    external_id=str(event["id"]),
                    kind=kind,
                    author=names.get(author) or short_npub(author),
                    author_name="",
                    text=str(event.get("content") or ""),
                    url=f"{WEB}/{note_id(event['id'])}",
                    published_at=_iso(event.get("created_at")),
                    parent_id=parent_id,
                )
            )
        return items

    async def history(
        self, client: httpx.AsyncClient, since: datetime
    ) -> list[OwnPost]:
        """The account's own notes since ``since``, newest first (M29S3).

        One relay query for kind 1 by the own pubkey (at most
        ``HISTORY_EVENT_LIMIT``); replies (notes with an ``e`` tag) are left
        out; the numbers come from :meth:`metrics` for those ids.

        Raises:
            AuthError: no key and no signer app.
            ApiError: no relay answered.
        """
        mine = own_pubkey()
        found, answered = await query(
            [
                {
                    "kinds": [1],
                    "authors": [mine],
                    "since": int(since.timestamp()),
                    "limit": HISTORY_EVENT_LIMIT,
                }
            ]
        )
        if not answered:
            raise ApiError("Nostr history: no relay answered", None)
        notes = [
            e
            for e in found
            if e.get("pubkey") == mine and e.get("kind") == 1 and not _e_refs(e)
        ]
        notes.sort(key=lambda e: int(e.get("created_at") or 0), reverse=True)
        numbers = (
            await self.metrics(client, [str(e["id"]) for e in notes]) if notes else {}
        )
        posts = []
        for event in notes:
            text = str(event.get("content") or "")
            mentions, tags, link = text_facts(text)
            row = numbers.get(str(event["id"])) or {}
            posts.append(
                OwnPost(
                    external_id=str(event["id"]),
                    url=f"{WEB}/{note_id(event['id'])}",
                    text=text,
                    posted_at=datetime.fromtimestamp(
                        int(event.get("created_at") or 0), UTC
                    ).isoformat(),
                    likes=row.get("likes"),
                    reposts=row.get("reposts"),
                    replies=row.get("replies"),
                    quotes=row.get("quotes"),
                    mentions=mentions,
                    tags=[
                        t[1]
                        for t in event.get("tags") or []
                        if len(t) > 1 and t[0] == "t"
                    ]
                    or tags,
                    has_link=link,
                )
            )
        return posts


async def _names(pubkeys: set[str]) -> dict[str, str]:
    if not pubkeys:
        return {}
    found, _ = await query([{"authors": sorted(pubkeys), "kinds": [0]}])
    names: dict[str, str] = {}
    for event in sorted(found, key=lambda e: e.get("created_at", 0)):
        try:
            meta = json.loads(event.get("content") or "{}")
        except ValueError:
            continue
        name = str(meta.get("name") or meta.get("display_name") or "").strip()
        if name:
            names[str(event["pubkey"])] = f"@{name}"
    return names


def _iso(stamp: Any) -> str | None:
    from datetime import UTC, datetime

    try:
        return datetime.fromtimestamp(int(stamp), UTC).isoformat()
    except (TypeError, ValueError, OSError):
        return None


CLIENT = NostrClient()
