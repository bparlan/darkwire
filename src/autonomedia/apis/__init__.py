"""Official-API transports: post, check the sign-in, read back through the API.

A platform listed in the ``api_platforms`` setting talks to its official API
instead of driving a browser (:func:`transport`). Each client module
(``mastodon``, ``bluesky``, ``threads``, ``farcaster`` through Neynar,
``nostr`` through relays, ``lens``, and
``buffer`` for X, LinkedIn and
Facebook Pages through Buffer) offers the same three calls on an
``httpx.AsyncClient``:

* ``verify(client)`` -> the account handle, or :class:`AuthError`;
* ``publish(client, text, key)`` -> :class:`Posted`;
* ``fetch(client, post_id)`` -> the text the platform stored.

:func:`publish` turns a call into the outcome vocabulary the browser path
uses, with one rule above all: a request that may have reached the platform
and has no clear answer is ``needs_review``, never retried blindly. A failure
before the post request (:class:`NotSent`) posted nothing and is ``failed``.
Credentials are secrets and live only in ``.env`` (``Settings`` properties).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from autonomedia.core.config import PROJECT_ROOT, settings
from autonomedia.core.status import FAILED, NEEDS_AUTH, NEEDS_REVIEW, PUBLISHED

logger = logging.getLogger("autonomedia.apis")

API = "api"
BROWSER = "browser"
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
EVIDENCE_DIR = PROJECT_ROOT / "storage" / "screenshots"
USER_AGENT = "Darkwire (personal publishing tool)"


class ApiError(RuntimeError):
    """The platform answered with an error; ``status`` is the HTTP code."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class AuthError(ApiError):
    """The credentials were refused (or are missing): reconnect, do not retry."""


class NotSent(ApiError):
    """A request before the post itself failed: nothing was sent.

    Clients raise it (through ``_http.before_send``) for lookups that run before
    the post request, so an unclear answer there is a definite failure, not
    ``needs_review``.
    """


@dataclass
class Posted:
    """What a client's ``publish`` returns for a post the platform accepted."""

    post_id: str
    url: str
    text: str
    raw: dict[str, Any] = field(default_factory=dict)
    # The id engagement reads use, when it differs from ``post_id``
    # (Bluesky: the at:// URI; the others: the post id itself).
    external_id: str = ""


@dataclass(frozen=True)
class Image:
    """A draft's stored image and its approved alt text (M33).

    The bytes are the stored, metadata-free copy; each client fits them to
    its platform's limits (``media.fit``) before it uploads.
    """

    data: bytes
    mime: str
    width: int
    height: int
    alt: str


# Engagement numbers for one post; ``None`` where the platform has no such count.
METRIC_NAMES = ("likes", "reposts", "replies", "quotes", "views")
Metrics = dict[str, int | None]


@dataclass
class InboxItem:
    """One reply, mention or quote addressed to the account."""

    external_id: str
    kind: str  # reply | mention | quote
    author: str
    text: str
    url: str
    published_at: str | None = None
    author_name: str = ""
    # The external id of the account's own post this answers, when known.
    parent_id: str | None = None


@dataclass
class OwnPost:
    """One of the account's own posts, as a history read returns it (M29).

    Clients that can list the account's own posts offer
    ``history(client, since) -> list[OwnPost]``; it is not part of
    :class:`Client`, and ``observe`` uses it where present.
    """

    external_id: str
    url: str
    text: str
    posted_at: str  # ISO-8601, UTC
    likes: int | None = None
    reposts: int | None = None
    replies: int | None = None
    quotes: int | None = None
    mentions: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    has_link: bool = False


_TEXT_MENTION = re.compile(r"(?<![\w@])@([A-Za-z0-9_][\w.-]*(?:@[\w.-]+\.\w+)?)")
_TEXT_TAG = re.compile(r"(?<![\w&#])#(\w*[^\W\d]\w*)")
_TEXT_LINK = re.compile(r"https?://", re.IGNORECASE)


def text_facts(text: str) -> tuple[list[str], list[str], bool]:
    """``(mentions, tags, has_link)`` read from a post's plain text (M29S3).

    For readers whose API does not list mentions or tags; a mention keeps its
    ``@`` and loses trailing punctuation.
    """
    mentions = [f"@{m.group(1).rstrip('.-')}" for m in _TEXT_MENTION.finditer(text)]
    tags = [m.group(1) for m in _TEXT_TAG.finditer(text)]
    return mentions, tags, bool(_TEXT_LINK.search(text))


def metrics_row(**values: Any) -> Metrics:
    """A metrics dict with every name present; non-numbers become ``None``."""
    row: Metrics = {}
    for name in METRIC_NAMES:
        value = values.get(name)
        row[name] = int(value) if isinstance(value, (int, float)) else None
    return row


class Client(Protocol):
    """The calls every official-API client offers, one instance per platform."""

    def missing(self) -> str | None:
        """What is missing from ``.env`` for this platform, or ``None``."""
        ...

    async def verify(self, client: httpx.AsyncClient) -> str:
        """Check the credentials and return the account handle.

        Raises:
            AuthError: the platform refused the credentials.
            ApiError: any other error answer.
        """
        ...

    async def publish(self, client: httpx.AsyncClient, text: str, key: str) -> Posted:
        """Post ``text`` once; ``key`` identifies this attempt.

        Raises:
            AuthError: the platform refused the credentials.
            ApiError: any other error answer.
        """
        ...

    async def fetch(self, client: httpx.AsyncClient, post_id: str) -> str:
        """Read back the text the platform stored for ``post_id``."""
        ...

    async def metrics(
        self, client: httpx.AsyncClient, external_ids: list[str]
    ) -> dict[str, Metrics]:
        """Engagement counts for the account's posts, keyed by external id."""
        ...

    async def inbox(
        self, client: httpx.AsyncClient, own_ids: list[str]
    ) -> list[InboxItem]:
        """Replies, mentions and quotes addressed to the account."""
        ...


def clients() -> dict[str, Client]:
    """Every API client, keyed by platform name (Buffer adds one per service)."""
    from autonomedia.apis import (
        bluesky,
        buffer,
        farcaster,
        lens,
        mastodon,
        nostr,
        threads,
    )

    return {
        "mastodon": mastodon.CLIENT,
        "bluesky": bluesky.CLIENT,
        "threads": threads.CLIENT,
        "farcaster": farcaster.CLIENT,
        "nostr": nostr.CLIENT,
        "lens": lens.CLIENT,
        **buffer.CLIENTS,
    }


def via(platform: str) -> str:
    """The service in between, when the API is not the platform's own."""
    from autonomedia.apis import buffer

    return "Buffer" if platform in buffer.SERVICES else ""


# Platforms with no browser path at all: always on their API.
API_ONLY = frozenset({"farcaster", "nostr", "lens"})


def transport(platform: str) -> str:
    """``api`` when the operator switched this platform to its official API."""
    if platform in API_ONLY or platform in settings.api_platforms:
        return API
    return BROWSER


def uses_api(platform: str) -> bool:
    """Whether ``platform`` posts through its API rather than the browser."""
    return transport(platform) == API


def missing(platform: str) -> str | None:
    """What is missing from ``.env`` for this platform, or ``None``."""
    return clients()[platform].missing()


def http_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """A new ``httpx.AsyncClient`` with the shared timeout and User-Agent.

    ``transport`` replaces the network layer (tests pass a mock transport).
    """
    return httpx.AsyncClient(
        timeout=TIMEOUT,
        headers={"User-Agent": USER_AGENT},
        transport=transport,
    )


def check(response: httpx.Response, what: str) -> dict[str, Any]:
    """The JSON object of a 2xx answer, or the matching error."""
    payload = check_json(response, what)
    if not isinstance(payload, dict):
        raise ApiError(f"{what}: unexpected answer", response.status_code)
    return payload


def check_json(response: httpx.Response, what: str) -> Any:
    """The JSON body (object or list) of a 2xx answer, or the matching error."""
    if response.status_code in (401, 403):
        raise AuthError(f"{what}: the platform refused the credentials", 401)
    if response.status_code >= 400:
        detail = ""
        try:
            body = response.json()
        except ValueError:
            detail = response.text[:200]
        else:
            if isinstance(body, dict):
                detail = str(body.get("error") or body.get("message") or "")[:200]
            else:  # a list or a bare value: show it as sent
                detail = response.text[:200]
        raise ApiError(
            f"{what}: HTTP {response.status_code}{f' ({detail})' if detail else ''}",
            response.status_code,
        )
    try:
        return response.json()
    except ValueError as exc:
        raise ApiError(f"{what}: the answer is not JSON", response.status_code) from exc


# --- sign-in checks, in the shape sessions.record_probes stores ----------------
async def probe(
    platform: str, *, transport_override: httpx.AsyncBaseTransport | None = None
) -> dict[str, Any]:
    """Verify one platform's credentials; ``live`` is ``None`` when unclear."""
    result: dict[str, Any] = {
        "platform": platform,
        "checked_at": datetime.now(UTC).isoformat(),
        "profile_path": str(settings.profile_dir(platform)),
        "live": None,
        "reason": "",
    }
    gap = missing(platform)
    if gap:
        result.update(live=False, reason=gap)
        return result
    try:
        async with http_client(transport_override) as client:
            handle = await clients()[platform].verify(client)
    except AuthError as exc:
        result.update(live=False, reason=str(exc))
        await asyncio.to_thread(_record_api_refusal, platform, result)
    except (ApiError, httpx.HTTPError) as exc:
        result.update(reason=f"API check unclear: {type(exc).__name__}: {exc}")
    else:
        await asyncio.to_thread(_record_api_check, platform, handle, result)
        result.update(live=True, handle=handle, reason="API credentials accepted")
    return result


def _record_api_refusal(platform: str, result: dict[str, Any]) -> None:
    from autonomedia.core import database  # local: database imports this package

    # The reason first: a reader that sees the new time sees its reason too.
    database.set_runtime_flag(f"api_refused_reason:{platform}", result["reason"])
    database.set_runtime_flag(f"api_refused:{platform}", result["checked_at"])


def _record_api_check(platform: str, handle: str, result: dict[str, Any]) -> None:
    from autonomedia.core import database  # local: database imports this package

    database.set_runtime_flag(f"api_handle:{platform}", handle)
    database.set_runtime_flag(f"api_checked:{platform}", result["checked_at"])


async def probe_all(platforms: list[str]) -> list[dict[str, Any]]:
    """Run :func:`probe` for every platform concurrently, in the given order."""
    import asyncio

    return list(await asyncio.gather(*(probe(p) for p in platforms)))


# --- publish ---------------------------------------------------------------------
def _evidence(platform: str, payload: dict[str, Any]) -> str:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"{uuid.uuid4().hex}_{platform}_publish_api.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(path)


async def publish(
    platform: str,
    text: str,
    key: str,
    *,
    image: Image | None = None,
    transport_override: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Post ``text`` once; return ``status`` plus url, observed text, evidence.

    ``key`` identifies this attempt (Mastodon uses it as the idempotency key,
    so a repeated request cannot post twice). With ``image`` (M33) the client's
    ``publish_with_image`` uploads it first; a failed upload sends nothing, so
    a post never goes out without its image.
    """
    gap = missing(platform)
    if gap:
        return {"status": NEEDS_AUTH, "error": gap}
    api = clients()[platform]
    with_image = getattr(api, "publish_with_image", None) if image else None
    if image is not None and with_image is None:
        return {
            "status": FAILED,
            "error": f"images are not supported on {platform}; nothing was sent",
        }
    async with http_client(transport_override) as client:
        try:
            if with_image is not None:
                posted = await with_image(client, text, key, image)
            else:
                posted = await api.publish(client, text, key)
        except AuthError as exc:
            return {"status": NEEDS_AUTH, "error": str(exc)}
        except NotSent as exc:
            return {"status": FAILED, "error": f"{exc}; nothing was sent"}
        except ApiError as exc:
            # A refusal (4xx) posted nothing; a server error may have.
            unclear = exc.status is None or exc.status >= 500
            return {
                "status": NEEDS_REVIEW if unclear else FAILED,
                "error": str(exc)
                + (
                    f"; open your {platform} profile to see whether it posted"
                    if unclear
                    else ""
                ),
            }
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            return {
                "status": FAILED,
                "error": f"could not reach {platform}: {exc}; nothing was sent",
            }
        except httpx.HTTPError as exc:
            return {
                "status": NEEDS_REVIEW,
                "error": f"{type(exc).__name__} after sending: the post may exist; "
                f"open your {platform} profile before retrying",
            }
        observed = posted.text
        try:
            observed = await api.fetch(client, posted.post_id) or observed
            verified = True
        except Exception as exc:  # noqa: BLE001 - posted; a failed read only unverifies
            logger.warning(
                "published post not read back",
                extra={"platform": platform, "error": f"{type(exc).__name__}: {exc}"},
            )
            verified = False
    evidence = _evidence(
        platform,
        {
            "transport": API,
            "platform": platform,
            "post_id": posted.post_id,
            "external_id": posted.external_id or posted.post_id,
            "url": posted.url,
            "read_back": verified,
            "observed_text": observed,
            "response": posted.raw,
        },
    )
    return {
        "status": PUBLISHED,
        "external_id": posted.external_id or posted.post_id,
        "url": posted.url,
        "observed_text": observed,
        "evidence_path": evidence,
    }


__all__ = [
    "API",
    "API_ONLY",
    "BROWSER",
    "METRIC_NAMES",
    "ApiError",
    "AuthError",
    "InboxItem",
    "Metrics",
    "NotSent",
    "OwnPost",
    "Posted",
    "check",
    "check_json",
    "clients",
    "metrics_row",
    "missing",
    "probe",
    "probe_all",
    "publish",
    "text_facts",
    "transport",
    "uses_api",
    "via",
]
