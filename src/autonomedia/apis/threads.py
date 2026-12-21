"""Threads' official API: post text to your own account, free (250 posts a day).

Setup (Meta's developer dashboard): create an app with the *Access the Threads
API* use case and the permissions ``threads_basic`` and
``threads_content_publish`` (and, for engagement, ``threads_manage_insights``
and ``threads_read_replies``); add yourself under App roles as a *Threads
Tester* and accept the invite in Threads (Settings > Account > Website
permissions). Generate a token for your account and put it in ``.env`` as
``THREADS_ACCESS_TOKEN``. A short-lived token (one hour) is exchanged for a
60-day one when ``THREADS_APP_SECRET`` is also set.

A long-lived token is refreshed here, at most once a week, and kept in
``runtime/api_tokens/threads.json`` (never in git); a new token in ``.env``
replaces it. Graph requests carry the token in the ``Authorization`` header,
never in the URL; only the token exchange and refresh endpoints take it (and
the app secret) as query parameters, as Meta documents them, and ``httpx``'s
request log is quieted (``core.logging``) so those URLs are never written.

A post is a container created first, then published: until the publish call,
nothing is visible, so any failure before it posted nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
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
from autonomedia.apis._http import (
    after_send,
    bearer,
    before_send,
    gather_limited,
    missing_env,
    poll,
    renewal_lock,
)
from autonomedia.apis.token_store import read_private_json, write_private_json
from autonomedia.core.config import settings

logger = logging.getLogger("autonomedia.apis.threads")

BASE = "https://graph.threads.net"
VERSION = "v1.0"
REFRESH_EVERY = timedelta(days=7)
MIN_TOKEN_AGE = timedelta(hours=24)
# A text container is usually ready at once; wait up to ~30 s as Meta advises.
READY_INTERVAL = 3.0
READY_TRIES = 10
ALT_TEXT_MAX = 1000  # Threads' alt_text limit
# Graph error codes: 190 bad/expired token, 10 and 200-299 missing permission.
AUTH_CODES = {190, 10}
RATE_CODES = {4, 17, 32, 613}
POST_FIELDS = "id,permalink,text,timestamp,username"
INSIGHTS = "views,likes,replies,reposts,quotes"
REPLY_FIELDS = "id,text,username,permalink,timestamp"
#: Fields of one own post in a history read, the page size and most pages.
HISTORY_FIELDS = "id,permalink,text,timestamp,media_type"
HISTORY_PAGE_SIZE = "100"
HISTORY_MAX_PAGES = 10
# A failed exchange of a short-lived token is tried again after this long.
EXCHANGE_RETRY_AFTER = timedelta(minutes=10)
# Words in Meta's refusal that mean the token is long-lived already. Unverified
# against a live answer: any other refusal is simply retried later.
LONG_LIVED_HINTS = ("long-lived", "long lived")


# --- the token -------------------------------------------------------------------
def store_path() -> Path:
    """Where the refreshed Threads token is kept (beside the database)."""
    return settings.db_path.parent / "api_tokens" / "threads.json"


def _seed_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def _read_store() -> dict[str, Any]:
    return read_private_json(store_path())


def _write_store(data: dict[str, Any]) -> None:
    write_private_json(store_path(), data)


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def current() -> dict[str, Any]:
    """The token record in use; a new ``.env`` token starts a fresh one."""
    seed = settings.threads_access_token
    store = _read_store()
    if store.get("seed") != _seed_hash(seed) or not store.get("access_token"):
        store = {
            "seed": _seed_hash(seed),
            "access_token": seed,
            "since": _now().isoformat(),
            "exchanged": False,
        }
        _write_store(store)
    return store


def _token() -> str:
    return str(current()["access_token"])


def stored_token() -> str:
    """The token the connect flow stored, used while ``.env`` has none."""
    store = _read_store()
    if store.get("seed") == _seed_hash("") and store.get("access_token"):
        return str(store["access_token"])
    return ""


def save_connected_token(token: str) -> None:
    """Keep a long-lived token from the connect flow (``.env`` still wins)."""
    _write_store(
        {
            "seed": _seed_hash(""),
            "access_token": token,
            "since": _now().isoformat(),
            "exchanged": True,
        }
    )


async def keep_fresh(client: httpx.AsyncClient) -> None:
    """Exchange a short-lived token once; refresh a long-lived one weekly.

    Failures are logged, never raised: the token in hand may still work, and
    the call that follows reports whether it does.
    """
    try:
        await _keep_fresh(client)
    except Exception as exc:  # noqa: BLE001 - the docstring's promise (audit B10)
        # Only the type: an httpx error can carry the URL, and with it the
        # token sent as a query parameter (audit A2).
        logger.warning(
            "threads token refresh failed", extra={"error": type(exc).__name__}
        )


async def _keep_fresh(client: httpx.AsyncClient) -> None:
    """:func:`keep_fresh` without the catch: the exchange or weekly refresh.

    One renewal at a time, re-reading the store inside the lock: a caller that
    waited sees the exchange or refresh another caller just made (audit v2.0 B9).
    """
    async with renewal_lock("threads"):
        await _renew(client)


def _exchange_due(store: dict[str, Any]) -> bool:
    if store.get("exchanged"):
        return False
    tried = _parse(store.get("exchange_tried_at"))
    return tried is None or _now() - tried >= EXCHANGE_RETRY_AFTER


def _says_long_lived(response: httpx.Response) -> bool:
    text = response.text.lower()
    return any(hint in text for hint in LONG_LIVED_HINTS)


async def _exchange(client: httpx.AsyncClient, store: dict[str, Any]) -> None:
    """Swap a short-lived token for a 60-day one; ``exchanged`` only on success.

    A refusal saying the token is long-lived already also ends the exchange.
    Any other failure (a wrong secret, a server error, a lost answer) is tried
    again after ``EXCHANGE_RETRY_AFTER`` (audit v2.0 B8).
    """
    store["exchange_tried_at"] = _now().isoformat()
    _write_store(store)
    response = await client.get(
        f"{BASE}/access_token",
        params={
            "grant_type": "th_exchange_token",
            "client_secret": settings.threads_app_secret,
            "access_token": store["access_token"],
        },
    )
    try:
        fresh = response.json().get("access_token") if response.is_success else None
    except (ValueError, AttributeError):
        fresh = None
    if fresh:
        store.update(access_token=str(fresh), since=_now().isoformat(), exchanged=True)
        logger.info("threads token exchanged for a long-lived one")
    elif response.is_client_error and _says_long_lived(response):
        store["exchanged"] = True
        logger.info("threads token is long-lived already")
    else:
        logger.warning(
            "threads token exchange failed; retried later",
            extra={"status": response.status_code},
        )
    _write_store(store)


async def _renew(client: httpx.AsyncClient) -> None:
    store = current()
    if settings.threads_app_secret and not store.get("exchanged"):
        if _exchange_due(store):
            await _exchange(client, store)
        return
    since = _parse(store.get("since")) or _now()
    if _now() - since < max(REFRESH_EVERY, MIN_TOKEN_AGE):
        return
    response = await client.get(
        f"{BASE}/refresh_access_token",
        params={
            "grant_type": "th_refresh_token",
            "access_token": store["access_token"],
        },
    )
    fresh = response.json().get("access_token") if response.status_code == 200 else None
    if fresh:
        store.update(access_token=fresh, since=_now().isoformat())
        _write_store(store)
        logger.info("threads token refreshed")
    else:
        logger.warning(
            "threads token refresh failed",
            extra={"status": response.status_code, "body": response.text[:200]},
        )


# --- requests --------------------------------------------------------------------
def graph_check(response: httpx.Response, what: str) -> dict[str, Any]:
    """The JSON body of a success, or the matching error (Graph error shape)."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    error = body.get("error")
    if response.status_code < 400 and not error:
        return body
    error = error if isinstance(error, dict) else {}
    code = error.get("code")
    message = str(error.get("error_user_msg") or error.get("message") or "")[:200]
    detail = f"HTTP {response.status_code}" + (f" ({message})" if message else "")
    if (
        response.status_code in (401, 403)
        or code in AUTH_CODES
        or (isinstance(code, int) and 200 <= code <= 299)
    ):
        raise AuthError(f"{what}: Threads refused the token: {detail}", 401)
    if code in RATE_CODES or response.status_code == 429:
        raise ApiError(f"{what}: Threads rate limit: {detail}", 429)
    status = response.status_code if response.status_code >= 400 else None
    raise ApiError(f"{what}: {detail}", status)


async def _get(
    client: httpx.AsyncClient, path: str, params: dict[str, str], what: str
) -> dict[str, Any]:
    response = await client.get(
        f"{BASE}/{VERSION}/{path}", params=params, headers=bearer(_token())
    )
    return graph_check(response, what)


async def _post(
    client: httpx.AsyncClient, path: str, data: dict[str, str], what: str
) -> dict[str, Any]:
    response = await client.post(
        f"{BASE}/{VERSION}/{path}", data=data, headers=bearer(_token())
    )
    return graph_check(response, what)


async def _image_fields(
    client: httpx.AsyncClient, text: str, image: Image
) -> dict[str, str]:
    """An IMAGE container's fields: the image hosted on Blossom (M34S2)."""
    from autonomedia.apis import blossom
    from autonomedia.media.fit import fit
    from autonomedia.media.limits import PLATFORM_LIMITS

    fitted = await asyncio.to_thread(fit, image.data, PLATFORM_LIMITS["threads"])
    blob = await blossom.upload(client, fitted.data, fitted.mime)
    fields = {"media_type": "IMAGE", "image_url": blob.url, "text": text}
    if image.alt.strip():
        fields["alt_text"] = image.alt.strip()[:ALT_TEXT_MAX]
    return fields


class ThreadsClient:
    """Threads Graph API client using the stored (and refreshed) access token."""

    def missing(self) -> str | None:
        """The missing ``.env`` setting (the access token), or ``None``.

        A token the connect flow stored counts as well (M28S2).
        """
        if not settings.threads_access_token and stored_token():
            return None
        return missing_env(("THREADS_ACCESS_TOKEN", settings.threads_access_token))

    async def _me(self, client: httpx.AsyncClient) -> dict[str, Any]:
        await keep_fresh(client)
        me = await _get(
            client, "me", {"fields": "id,username"}, "Threads sign-in check"
        )
        if not me.get("id"):
            raise AuthError("Threads sign-in check: no account in the answer")
        return me

    async def verify(self, client: httpx.AsyncClient) -> str:
        """Refresh the token if due, then read ``GET /me`` (id and username).

        Returns:
            The account handle as ``@username``.

        Raises:
            AuthError: the token was refused, or the answer names no account.
            ApiError: any other error answer, including a rate limit (status 429).
        """
        return f"@{(await self._me(client)).get('username', '')}"

    async def publish(self, client: httpx.AsyncClient, text: str, key: str) -> Posted:
        """Post a text thread; see :meth:`_thread`."""
        return await self._thread(client, text, key, None)

    async def publish_with_image(
        self, client: httpx.AsyncClient, text: str, key: str, image: Image
    ) -> Posted:
        """Host ``image`` on Blossom, then post an IMAGE thread from its URL (M34S2).

        Threads fetches the image from the public URL; the alt text goes as
        ``alt_text``. A failed upload, or a container that errors, posts nothing;
        an error after the upload names the blob left public (audit C7).
        """
        from autonomedia.apis import blossom

        with blossom.noting_uploads():
            return await self._thread(client, text, key, image)

    async def _thread(
        self, client: httpx.AsyncClient, text: str, key: str, image: Image | None
    ) -> Posted:
        """Create a container, wait until it is ready, publish it.

        The post is read back afterwards for its permalink and text; if that read
        fails, the profile URL and the sent text stand in.

        Args:
            client: the HTTP client to send the requests with.
            text: the post text.
            key: kept in ``raw`` only; Threads has no idempotency key.

        Returns:
            The post with the published media id as ``post_id``.

        Raises:
            AuthError: the token was refused.
            ApiError: the container was refused, errored, expired or never became
                ready (status 422, nothing posted), or the publish call failed or
                returned no post id.
        """
        # Until the publish call nothing is visible: any failure posted nothing.
        with before_send("Threads post (before publishing)"):
            me = await self._me(client)
            user = str(me["id"])
            fields = {"media_type": "TEXT", "text": text}
            if image is not None:
                fields = await _image_fields(client, text, image)
            container = await _post(
                client, f"{user}/threads", fields, "Threads post (create)"
            )
            creation_id = str(container.get("id") or "")
            if not creation_id:
                # No container: nothing can have been published.
                raise ApiError("Threads post (create): the answer has no id", 422)
            await self._wait_ready(client, creation_id)
        # From here the post may go live: a lost answer is unclear, not failed.
        published = await _post(
            client,
            f"{user}/threads_publish",
            {"creation_id": creation_id},
            "Threads post (publish)",
        )
        media_id = str(published.get("id") or "")
        if not media_id:
            raise ApiError("Threads post (publish): the answer has no post id", None)
        try:
            with after_send("Threads read"):
                post = await _get(
                    client, media_id, {"fields": POST_FIELDS}, "Threads read"
                )
        except ApiError:
            post = {}  # posted; the profile link and sent text stand in
        url = str(post.get("permalink") or "")
        if not url:
            url = f"https://www.threads.com/@{me.get('username', '')}"
        return Posted(
            post_id=media_id,
            url=url,
            text=str(post.get("text") or text),
            raw={
                "creation_id": creation_id,
                "media_id": media_id,
                "permalink_reported": bool(post.get("permalink")),
                "timestamp": post.get("timestamp"),
                "attempt_key": key,
            },
        )

    async def _wait_ready(self, client: httpx.AsyncClient, creation_id: str) -> None:
        last = {"status": ""}

        async def ready() -> bool | None:
            info = await _get(
                client,
                creation_id,
                {"fields": "status,error_message"},
                "Threads post (status)",
            )
            status = last["status"] = str(info.get("status") or "")
            if status in ("FINISHED", "PUBLISHED"):
                return True
            if status in ("ERROR", "EXPIRED"):
                reason = info.get("error_message") or status
                raise ApiError(f"Threads refused the post: {reason}", 422)
            return None

        if await poll(ready, READY_TRIES, READY_INTERVAL):
            return
        # Never published: the container expires by itself within a day.
        raise ApiError(
            f"Threads post not ready to publish (still {last['status']!r})", 422
        )

    async def fetch(self, client: httpx.AsyncClient, post_id: str) -> str:
        """Read the post's text back from the Graph API.

        Raises:
            AuthError: the token was refused.
            ApiError: any other error answer.
        """
        post = await _get(client, post_id, {"fields": "text"}, "Threads read-back")
        return str(post.get("text") or "")

    async def metrics(
        self, client: httpx.AsyncClient, external_ids: list[str]
    ) -> dict[str, Metrics]:
        """Post insights; needs the ``threads_manage_insights`` permission.

        One request per post, a few at once.
        """
        await keep_fresh(client)

        async def read(media_id: str) -> Metrics:
            body = await _get(
                client, f"{media_id}/insights", {"metric": INSIGHTS}, "Threads numbers"
            )
            values: dict[str, Any] = {}
            for entry in body.get("data") or []:
                total = (entry.get("total_value") or {}).get("value")
                if total is None and entry.get("values"):
                    total = entry["values"][-1].get("value")
                values[str(entry.get("name"))] = total
            return metrics_row(**values)

        rows = await gather_limited(external_ids, read)
        return dict(zip(external_ids, rows, strict=True))

    async def inbox(
        self, client: httpx.AsyncClient, own_ids: list[str]
    ) -> list[InboxItem]:
        """Direct replies to the account's recent posts (``threads_read_replies``).

        One request per post, a few at once; items keep the order of ``own_ids``.
        A post whose replies cannot be read is skipped and counted in a warning
        (audit v2.0 B7), unless every post failed or the token was refused:
        then the first error is raised.
        """
        await keep_fresh(client)
        failures: list[Exception] = []

        async def read(media_id: str) -> list[Any]:
            try:
                body = await _get(
                    client,
                    f"{media_id}/replies",
                    {"fields": REPLY_FIELDS},
                    "Threads replies",
                )
            except AuthError:
                raise
            except (ApiError, httpx.HTTPError) as exc:
                failures.append(exc)
                return []
            return list(body.get("data") or [])

        pages = await gather_limited(own_ids, read)
        if failures:
            if len(failures) == len(own_ids):
                raise failures[0]
            logger.warning(
                "threads replies unreadable for some posts",
                extra={
                    "skipped": len(failures),
                    "of": len(own_ids),
                    "error": type(failures[0]).__name__,
                },
            )
        items: list[InboxItem] = []
        for media_id, replies in zip(own_ids, pages, strict=True):
            for reply in replies:
                if not reply.get("id"):
                    continue
                items.append(
                    InboxItem(
                        external_id=str(reply["id"]),
                        kind="reply",
                        author=f"@{reply.get('username', 'unknown')}",
                        text=str(reply.get("text") or ""),
                        url=str(reply.get("permalink") or ""),
                        published_at=reply.get("timestamp"),
                        parent_id=media_id,
                    )
                )
        return items

    async def history(
        self, client: httpx.AsyncClient, since: datetime
    ) -> list[OwnPost]:
        """The account's own threads since ``since``, newest first (M29S3).

        ``GET /me/threads`` with ``since`` (Unix seconds), paging with the
        ``after`` cursor. Reposts (``REPOST_FACADE``) are skipped. Numbers
        stay ``None``: insights cost one request per post.

        Raises:
            AuthError: the token was refused.
            ApiError: any other error answer.
        """
        await keep_fresh(client)
        posts: list[OwnPost] = []
        params = {
            "fields": HISTORY_FIELDS,
            "since": str(int(since.timestamp())),
            "limit": HISTORY_PAGE_SIZE,
        }
        for _ in range(HISTORY_MAX_PAGES):
            body = await _get(client, "me/threads", params, "Threads history")
            for item in body.get("data") or []:
                if (
                    not isinstance(item, dict)
                    or item.get("media_type") == "REPOST_FACADE"
                ):
                    continue
                try:
                    posted = datetime.fromisoformat(str(item.get("timestamp") or ""))
                except ValueError:
                    continue
                if posted < since or not item.get("id"):
                    continue
                text = str(item.get("text") or "")
                mentions, tags, link = text_facts(text)
                posts.append(
                    OwnPost(
                        external_id=str(item["id"]),
                        url=str(item.get("permalink") or ""),
                        text=text,
                        posted_at=posted.astimezone(UTC).isoformat(),
                        mentions=mentions,
                        tags=tags,
                        has_link=link,
                    )
                )
            after = ((body.get("paging") or {}).get("cursors") or {}).get("after")
            if not after or not (body.get("paging") or {}).get("next"):
                break
            params = {**params, "after": str(after)}
        return posts


CLIENT = ThreadsClient()
