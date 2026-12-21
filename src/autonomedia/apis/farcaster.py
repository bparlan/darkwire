"""Farcaster through Neynar's API: cast, check the signer, read back and engage.

Two values in ``.env``: ``NEYNAR_API_KEY`` (dev.neynar.com, free plan) and
``NEYNAR_SIGNER_UUID``, the signer Darkwire posts with. The signer is made once
with ``autonomedia-ideas farcaster-signer``: Neynar creates a key, the request
is signed by the custody key of a Farcaster account (yours, or a separate app
account) from its recovery phrase, typed into a hidden prompt and never stored,
and you approve the key in the Farcaster app. Neynar sponsors the onchain fee
and charges credits instead.

A cast carries an ``idem`` key per attempt, so a repeated request cannot cast
twice. Regular casts hold 320 bytes of text.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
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
    check,
    metrics_row,
    text_facts,
)
from autonomedia.apis._http import before_send, missing_env
from autonomedia.apis.token_store import chunked
from autonomedia.core.config import settings

#: Seconds an approved signer's account lookup is reused.
ACCOUNT_CACHE_SECONDS = 3600

BASE = "https://api.neynar.com/v2/farcaster"
WEB = "https://farcaster.xyz"
CAST_BYTES = 320
BULK = 25
#: Casts per history page (Neynar allows up to 150) and the most pages read.
HISTORY_PAGE_SIZE = "150"
HISTORY_MAX_PAGES = 10
# Farcaster's SignedKeyRequestValidator on OP Mainnet (farcasterxyz/contracts,
# hub-monorepo core/eth/contracts/signedKeyRequestValidator.ts).
EIP712_DOMAIN = {
    "name": "Farcaster SignedKeyRequestValidator",
    "version": "1",
    "chainId": 10,
    "verifyingContract": "0x00000000FC700472606ED4fA22623Acf62c60553",
}
EIP712_TYPES = {
    "SignedKeyRequest": [
        {"name": "requestFid", "type": "uint256"},
        {"name": "key", "type": "bytes"},
        {"name": "deadline", "type": "uint256"},
    ]
}

# fid and username of the signer's account, looked up once per process.
_account: dict[str, Any] = {}


def _headers() -> dict[str, str]:
    return {"x-api-key": settings.neynar_api_key}


def cast_url(username: str, cast_hash: str) -> str:
    """The cast's page: the author and the hash's first 8 hex digits."""
    return f"{WEB}/{username}/{cast_hash[:10]}"


def idem(key: str) -> str:
    """Neynar's idempotency key: 16 characters derived from the attempt key."""
    return hashlib.sha256(key.encode()).hexdigest()[:16]


async def signer(client: httpx.AsyncClient, signer_uuid: str) -> dict[str, Any]:
    """Neynar's record of a signer (``GET /signer/``): status, fid, public key.

    Raises:
        AuthError: the API key was refused.
        ApiError: any other error answer.
    """
    response = await client.get(
        f"{BASE}/signer/", params={"signer_uuid": signer_uuid}, headers=_headers()
    )
    return check(response, "Farcaster signer")


async def user(client: httpx.AsyncClient, fid: int) -> dict[str, Any]:
    """Neynar's profile of the account ``fid`` (``GET /user/bulk/``).

    Raises:
        AuthError: the API key was refused.
        ApiError: any other error answer, or no such account (404).
    """
    response = await client.get(
        f"{BASE}/user/bulk/", params={"fids": str(fid)}, headers=_headers()
    )
    users = check(response, "Farcaster user").get("users") or []
    if not users:
        raise ApiError(f"Farcaster user: no account with fid {fid}", 404)
    return dict(users[0])


class FarcasterClient:
    """Farcaster client through Neynar's API, casting with the configured signer."""

    def missing(self) -> str | None:
        """The missing ``.env`` settings (API key, signer uuid), or ``None``."""
        return missing_env(
            ("NEYNAR_API_KEY", settings.neynar_api_key),
            ("NEYNAR_SIGNER_UUID", settings.neynar_signer_uuid),
        )

    async def account(
        self, client: httpx.AsyncClient, *, fresh: bool = False
    ) -> dict[str, Any]:
        """The signer's account; :class:`AuthError` unless it is approved.

        Returns a copy of the cached lookup; ``fresh`` asks Neynar again. A new
        lookup replaces the cache only once it succeeded.
        """
        key = settings.neynar_signer_uuid
        if (
            not fresh
            and _account.get("signer") == key
            and time.monotonic() - _account["at"] < ACCOUNT_CACHE_SECONDS
        ):
            return dict(_account)
        found = await signer(client, key)
        status = found.get("status")
        if status != "approved" or not found.get("fid"):
            raise AuthError(
                f"Farcaster signer is {status or 'unknown'}: "
                "run `autonomedia-ideas farcaster-signer` and approve it"
            )
        profile = await user(client, int(found["fid"]))
        looked_up = {
            "signer": key,
            "fid": int(found["fid"]),
            "username": str(profile.get("username") or ""),
            "at": time.monotonic(),
        }
        _account.clear()
        _account.update(looked_up)
        return dict(looked_up)

    async def verify(self, client: httpx.AsyncClient) -> str:
        """Look the signer and its account up afresh, ignoring the cached account.

        Returns:
            The account handle as ``@username``.

        Raises:
            AuthError: the API key was refused, or the signer is not approved.
            ApiError: any other error answer.
        """
        # A check always asks Neynar afresh; the cache is replaced, never
        # emptied, so a publish running meanwhile keeps its account.
        return f"@{(await self.account(client, fresh=True))['username']}"

    async def publish(self, client: httpx.AsyncClient, text: str, key: str) -> Posted:
        """Cast ``text`` (no image); see :meth:`_cast`."""
        return await self._cast(client, text, key, None)

    async def publish_with_image(
        self, client: httpx.AsyncClient, text: str, key: str, image: Image
    ) -> Posted:
        """Host ``image`` on Blossom, then cast with it as an embed (M34).

        Farcaster embeds carry no alt text; the image is fitted to
        ``PLATFORM_LIMITS["farcaster"]``. The length and signer checks run
        before the upload (audit C7), so a cast refused for those leaves no
        public image behind. A failed upload sends nothing.
        """
        from autonomedia.apis import blossom
        from autonomedia.media.fit import fit
        from autonomedia.media.limits import PLATFORM_LIMITS

        me = await self._precheck(client, text)
        with blossom.noting_uploads():
            with before_send("Farcaster image upload (before sending)"):
                fitted = await asyncio.to_thread(
                    fit, image.data, PLATFORM_LIMITS["farcaster"]
                )
                blob = await blossom.upload(client, fitted.data, fitted.mime)
            return await self._cast(client, text, key, blob.url, me=me)

    async def _precheck(self, client: httpx.AsyncClient, text: str) -> dict[str, Any]:
        """The checks before any request that sends: length, then the signer.

        Returns the signer's account. Raises ``ApiError`` (422) for a cast that
        is too long, ``AuthError`` or ``NotSent`` for the signer lookup.
        """
        if len(text.encode("utf-8")) > CAST_BYTES:
            raise ApiError(
                f"Farcaster post: {len(text.encode('utf-8'))} bytes, "
                f"a cast holds {CAST_BYTES}",
                422,
            )
        with before_send("Farcaster signer lookup"):
            return await self.account(client)

    async def _cast(
        self,
        client: httpx.AsyncClient,
        text: str,
        key: str,
        image_url: str | None,
        *,
        me: dict[str, Any] | None = None,
    ) -> Posted:
        """Cast ``text`` with ``POST /cast/`` through the approved signer.

        Args:
            client: the HTTP client to send the requests with.
            text: the cast text, at most ``CAST_BYTES`` UTF-8 bytes.
            key: hashed into Neynar's ``idem`` key, so a repeated request with the
                same key does not cast twice.
            image_url: an embed URL, or ``None``.
            me: the signer's account from :meth:`_precheck`, when it already ran.

        Returns:
            The cast, with its hash as both ``post_id`` and ``external_id``.

        Raises:
            AuthError: the API key was refused, or the signer is not approved.
            ApiError: the text is too long (422, nothing sent), any other error
                answer, or no cast hash in the answer.
        """
        if me is None:
            me = await self._precheck(client, text)
        response = await client.post(
            f"{BASE}/cast/",
            headers=_headers(),
            json={
                "signer_uuid": settings.neynar_signer_uuid,
                "text": text,
                "idem": idem(key),
                **({"embeds": [{"url": image_url}]} if image_url else {}),
            },
        )
        cast = check(response, "Farcaster post").get("cast") or {}
        cast_hash = str(cast.get("hash") or "")
        if not cast_hash:
            raise ApiError("Farcaster post: the answer has no cast hash", None)
        username = str((cast.get("author") or {}).get("username") or me["username"])
        return Posted(
            post_id=cast_hash,
            url=cast_url(username, cast_hash),
            text=str(cast.get("text") or text),
            raw={"hash": cast_hash, "fid": me["fid"], "idem": idem(key)},
            external_id=cast_hash,
        )

    async def fetch(self, client: httpx.AsyncClient, post_id: str) -> str:
        """Read the cast's text back by hash (``GET /cast/``).

        Raises:
            AuthError: the API key was refused.
            ApiError: any other error answer.
        """
        response = await client.get(
            f"{BASE}/cast/",
            params={"identifier": post_id, "type": "hash"},
            headers=_headers(),
        )
        cast = check(response, "Farcaster read-back").get("cast") or {}
        return str(cast.get("text") or "")

    async def metrics(
        self, client: httpx.AsyncClient, external_ids: list[str]
    ) -> dict[str, Metrics]:
        """Counts per cast from ``GET /casts/``, ``BULK`` hashes per request.

        Likes are ``likes_count``, reposts ``recasts_count``, replies the reply
        count; quotes and views are ``None``.

        Args:
            client: the HTTP client to send the requests with.
            external_ids: the cast hashes to read.

        Returns:
            Metrics keyed by the cast hash Neynar returned.

        Raises:
            AuthError: the API key was refused.
            ApiError: any other error answer.
        """
        found: dict[str, Metrics] = {}
        for chunk in chunked(external_ids, BULK):
            response = await client.get(
                f"{BASE}/casts/", params={"casts": ",".join(chunk)}, headers=_headers()
            )
            body = check(response, "Farcaster numbers")
            for cast in (body.get("result") or {}).get("casts") or []:
                reactions = cast.get("reactions") or {}
                found[str(cast.get("hash"))] = metrics_row(
                    likes=reactions.get("likes_count"),
                    reposts=reactions.get("recasts_count"),
                    replies=(cast.get("replies") or {}).get("count"),
                )
        return found

    async def inbox(
        self, client: httpx.AsyncClient, own_ids: list[str]
    ) -> list[InboxItem]:
        """Mentions, replies and quotes from the account's notifications."""
        me = await self.account(client)
        response = await client.get(
            f"{BASE}/notifications/",
            params={
                "fid": str(me["fid"]),
                "type": "mentions,replies,quotes",
                "limit": "25",
            },
            headers=_headers(),
        )
        items: list[InboxItem] = []
        for note in (
            check(response, "Farcaster notifications").get("notifications") or []
        ):
            kind = {"mention": "mention", "reply": "reply", "quote": "quote"}.get(
                str(note.get("type"))
            )
            cast = note.get("cast") or {}
            if kind is None or not cast.get("hash"):
                continue
            author = cast.get("author") or {}
            username = str(author.get("username") or "unknown")
            parent = cast.get("parent_hash") if kind == "reply" else None
            if kind == "quote":
                for embed in cast.get("embeds") or []:
                    quoted = embed.get("cast_id") or embed.get("cast") or {}
                    if quoted.get("hash"):
                        parent = quoted["hash"]
                        break
            items.append(
                InboxItem(
                    external_id=str(cast["hash"]),
                    kind=kind,
                    author=f"@{username}",
                    author_name=str(author.get("display_name") or ""),
                    text=str(cast.get("text") or ""),
                    url=cast_url(username, str(cast["hash"])),
                    published_at=cast.get("timestamp"),
                    parent_id=str(parent) if parent else None,
                )
            )
        return items

    async def history(
        self, client: httpx.AsyncClient, since: datetime
    ) -> list[OwnPost]:
        """The account's own casts since ``since``, newest first (M29S3).

        ``GET /feed/user/casts`` for the signer's fid without replies, paging
        with ``next.cursor``. Recasts of others are left out by the feed.

        Raises:
            AuthError: the API key was refused, or the signer is not approved.
            ApiError: any other error answer.
        """
        me = await self.account(client)
        posts: list[OwnPost] = []
        params = {
            "fid": str(me["fid"]),
            "include_replies": "false",
            "limit": HISTORY_PAGE_SIZE,
        }
        for _ in range(HISTORY_MAX_PAGES):
            response = await client.get(
                f"{BASE}/feed/user/casts", params=params, headers=_headers()
            )
            body = check(response, "Farcaster history")
            for cast in body.get("casts") or []:
                if not isinstance(cast, dict) or not cast.get("hash"):
                    continue
                if (cast.get("author") or {}).get("fid") not in (None, me["fid"]):
                    continue
                try:
                    posted = datetime.fromisoformat(
                        str(cast.get("timestamp") or "").replace("Z", "+00:00")
                    )
                except ValueError:
                    continue
                if posted < since:
                    return posts
                text = str(cast.get("text") or "")
                mentions, tags, link = text_facts(text)
                listed = [
                    f"@{p['username']}"
                    for p in cast.get("mentioned_profiles") or []
                    if isinstance(p, dict) and p.get("username")
                ]
                reactions = cast.get("reactions") or {}
                posts.append(
                    OwnPost(
                        external_id=str(cast["hash"]),
                        url=cast_url(str(me["username"]), str(cast["hash"])),
                        text=text,
                        posted_at=posted.astimezone(UTC).isoformat(),
                        likes=_count(reactions.get("likes_count")),
                        reposts=_count(reactions.get("recasts_count")),
                        replies=_count((cast.get("replies") or {}).get("count")),
                        mentions=listed or mentions,
                        tags=tags,
                        has_link=link
                        or any("url" in e for e in cast.get("embeds") or []),
                    )
                )
            cursor = (body.get("next") or {}).get("cursor")
            if not cursor:
                break
            params = {**params, "cursor": str(cursor)}
        return posts


# --- one-time signer setup (``autonomedia-ideas farcaster-signer``) ---------------
def phrase_address(phrase: str, path: str) -> str:
    """The address a recovery phrase opens at ``path``; ``ValueError`` if invalid.

    The error never repeats the phrase.
    """
    from eth_account import Account

    words = phrase.split()
    if not words:
        raise ValueError("no recovery phrase was entered")
    if len(words) not in (12, 15, 18, 21, 24):
        raise ValueError(
            f"a recovery phrase has 12 or 24 words; this one has {len(words)}"
        )
    Account.enable_unaudited_hdwallet_features()
    try:
        return str(Account.from_mnemonic(" ".join(words), account_path=path).address)
    except Exception:  # noqa: BLE001 - eth-account's errors echo the words
        raise ValueError(
            "that is not a valid recovery phrase (check the spelling and order)"
        ) from None


def sign_key_request(
    phrase: str, app_fid: int, public_key: str, deadline: int, path: str
) -> tuple[str, str]:
    """Sign a SignedKeyRequest; return (signature hex, signing address).

    The phrase only lives in this call: nothing is logged or stored.
    """
    from eth_account import Account

    Account.enable_unaudited_hdwallet_features()
    account = Account.from_mnemonic(phrase.strip(), account_path=path)
    signed = Account.sign_typed_data(
        account.key,
        domain_data=EIP712_DOMAIN,
        message_types=EIP712_TYPES,
        message_data={
            "requestFid": app_fid,
            "key": bytes.fromhex(public_key.removeprefix("0x")),
            "deadline": deadline,
        },
    )
    return "0x" + signed.signature.hex().removeprefix("0x"), account.address


async def create_signer(client: httpx.AsyncClient) -> dict[str, Any]:
    """Ask Neynar for a new signer key (``POST /signer/``); its uuid and public key.

    Raises:
        AuthError: the API key was refused.
        ApiError: any other error answer.
    """
    response = await client.post(f"{BASE}/signer/", headers=_headers())
    return check(response, "Farcaster new signer")


async def register_signer(
    client: httpx.AsyncClient,
    signer_uuid: str,
    app_fid: int,
    deadline: int,
    signature: str,
) -> dict[str, Any]:
    """Submit the signed key request for ``signer_uuid``, sponsored by Neynar.

    Args:
        client: the HTTP client to send the request with.
        signer_uuid: the signer from :func:`create_signer`.
        app_fid: the fid of the account that signed the request.
        deadline: the request's deadline, as signed.
        signature: the signature from :func:`sign_key_request`.

    Returns:
        Neynar's answer, with the ``signer_approval_url`` to open in Farcaster.

    Raises:
        AuthError: the API key was refused.
        ApiError: any other error answer.
    """
    response = await client.post(
        f"{BASE}/signer/signed_key/",
        headers=_headers(),
        json={
            "signer_uuid": signer_uuid,
            "app_fid": app_fid,
            "deadline": deadline,
            "signature": signature,
            "sponsor": {"sponsored_by_neynar": True},
        },
    )
    return check(response, "Farcaster signer request")


def _count(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) else None


CLIENT = FarcasterClient()
