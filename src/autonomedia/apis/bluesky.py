"""Bluesky's official API (AT Protocol) with an app password.

Create an app password under Settings > Privacy and security > App passwords
(never use the account password) and put ``BLUESKY_HANDLE`` and
``BLUESKY_APP_PASSWORD`` in ``.env``. A session is created once and reused for
``SESSION_REUSE`` (session creation is rate-limited by the server).

Bluesky stores a post as plain text plus *facets*: byte ranges that make a
link, a mention or a hashtag clickable. :func:`facets` builds them; a mention
whose handle does not resolve stays plain text.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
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
)
from autonomedia.apis._http import bearer, before_send, gather_limited, missing_env
from autonomedia.apis.token_store import chunked
from autonomedia.content.language import post_language
from autonomedia.core.config import settings

#: URIs per ``app.bsky.feed.getPosts`` call (the AppView's limit).
GET_POSTS_BATCH = 25
#: Feed items per ``getAuthorFeed`` page (the AppView allows up to 100) and the
#: most pages one history read follows.
HISTORY_PAGE_SIZE = "100"
HISTORY_MAX_PAGES = 10

SESSION_REUSE = 60 * 60  # seconds; access tokens last about two hours
POST = "app.bsky.feed.post"
EMBED_IMAGES = "app.bsky.embed.images"
PUBLIC_API = "https://public.api.bsky.app"  # handle lookups, no sign-in

_URL = re.compile(r"https?://[^\s<>\"]+")
_MENTION = re.compile(
    r"(?<![\w@])@((?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
    r"[a-zA-Z](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)"
)

_TAG = re.compile(r"(?<![\w&#])#(\w*[^\W\d]\w*)")
_TRAILING = ".,;:!?)]}'\""


@dataclass
class _Session:
    did: str
    handle: str
    token: str
    at: float
    pds: str = ""
    oauth: bool = False


_session: dict[str, _Session] = {}


def _span(text: str, start: int, end: int) -> dict[str, int]:
    return {
        "byteStart": len(text[:start].encode("utf-8")),
        "byteEnd": len(text[:end].encode("utf-8")),
    }


def link_and_tag_facets(text: str) -> list[dict[str, Any]]:
    """Link and hashtag facets for ``text``, without any network lookup.

    Trailing punctuation is trimmed off a URL, and a ``#`` inside a link is
    not a hashtag. Byte offsets are UTF-8, as Bluesky expects.

    Returns:
        Link facets first, then tag facets (not sorted by position).
    """
    found: list[dict[str, Any]] = []
    for match in _URL.finditer(text):
        url = match.group(0).rstrip(_TRAILING)
        end = match.start() + len(url)
        found.append(
            {
                "index": _span(text, match.start(), end),
                "features": [{"$type": "app.bsky.richtext.facet#link", "uri": url}],
            }
        )
    links = [(f["index"]["byteStart"], f["index"]["byteEnd"]) for f in found]
    for match in _TAG.finditer(text):
        index = _span(text, match.start(), match.end())
        if any(a <= index["byteStart"] < b for a, b in links):
            continue  # a #fragment inside a link
        found.append(
            {
                "index": index,
                "features": [
                    {"$type": "app.bsky.richtext.facet#tag", "tag": match.group(1)}
                ],
            }
        )
    return found


async def facets(client: httpx.AsyncClient, text: str) -> list[dict[str, Any]]:
    """Links, hashtags and resolvable mentions as facets, in text order."""
    found = link_and_tag_facets(text)
    for match in _MENTION.finditer(text):
        handle = match.group(1).rstrip(_TRAILING)
        response = await client.get(
            f"{PUBLIC_API}/xrpc/com.atproto.identity.resolveHandle",
            params={"handle": handle},
        )
        if response.status_code != 200:
            continue
        did = response.json().get("did")
        if not did:
            continue
        found.append(
            {
                "index": _span(text, match.start(), match.start() + 1 + len(handle)),
                "features": [{"$type": "app.bsky.richtext.facet#mention", "did": did}],
            }
        )
    return sorted(found, key=lambda facet: facet["index"]["byteStart"])


class BlueskyClient:
    """Bluesky (AT Protocol) client signing in with the handle and app password."""

    def _oauth(self) -> bool:
        """Sign in through the connect flow's OAuth session (M28S2)?

        Only when no app password is set: ``.env`` always wins.
        """
        from autonomedia.apis import atproto_oauth

        if settings.bluesky_handle and settings.bluesky_app_password:
            return False
        return bool(atproto_oauth.read_session().get("access_token"))

    def missing(self) -> str | None:
        """The missing ``.env`` settings (handle, app password), or ``None``.

        An OAuth session from the connect flow counts as well.
        """
        if self._oauth():
            return None
        return missing_env(
            ("BLUESKY_HANDLE", settings.bluesky_handle),
            ("BLUESKY_APP_PASSWORD", settings.bluesky_app_password),
        )

    async def _login(
        self, client: httpx.AsyncClient, *, fresh: bool = False
    ) -> _Session:
        if self._oauth():
            from autonomedia.apis import atproto_oauth

            stored = atproto_oauth.read_session()
            return _Session(
                did=str(stored["did"]),
                handle=str(stored["handle"]),
                token="",
                at=time.monotonic(),
                pds=str(stored["pds"]),
                oauth=True,
            )
        key = f"{settings.bluesky_pds_url}|{settings.bluesky_handle}"
        cached = _session.get(key)
        if cached and not fresh and time.monotonic() - cached.at < SESSION_REUSE:
            return cached
        response = await client.post(
            f"{settings.bluesky_pds_url}/xrpc/com.atproto.server.createSession",
            json={
                "identifier": settings.bluesky_handle,
                "password": settings.bluesky_app_password,
            },
        )
        if response.status_code == 400:  # wrong identifier or password
            raise AuthError("Bluesky sign-in: the app password was refused", 400)
        body = check(response, "Bluesky sign-in")
        session = _Session(
            did=str(body.get("did") or ""),
            handle=str(body.get("handle") or settings.bluesky_handle),
            token=str(body.get("accessJwt") or ""),
            at=time.monotonic(),
            pds=settings.bluesky_pds_url,
        )
        if not session.did or not session.token:
            raise AuthError("Bluesky sign-in: no session in the answer")
        _session[key] = session
        return session

    async def verify(self, client: httpx.AsyncClient) -> str:
        """Create a fresh session (``com.atproto.server.createSession``).

        Returns:
            The account handle as ``@handle``.

        Raises:
            AuthError: the app password was refused, or no session came back.
            ApiError: any other error answer.
        """
        session = await self._login(client, fresh=True)
        if session.oauth:  # prove the tokens work, not just that they exist
            response = await self._pds(
                client,
                session,
                "GET",
                "/xrpc/com.atproto.server.getSession",
            )
            if response.status_code == 401:
                raise AuthError("Bluesky: the OAuth session was refused", 401)
            check(response, "Bluesky session")
        return f"@{session.handle}"

    async def _pds(
        self,
        client: httpx.AsyncClient,
        session: _Session,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> httpx.Response:
        """An authenticated call to the account's PDS (app password or OAuth)."""
        url = f"{session.pds}{path}"
        if session.oauth:
            from autonomedia.apis import atproto_oauth

            return await atproto_oauth.request(client, method, url, **kwargs)
        headers = {**bearer(session.token), **(kwargs.pop("headers", None) or {})}
        return await client.request(method, url, headers=headers, **kwargs)

    async def publish(self, client: httpx.AsyncClient, text: str, key: str) -> Posted:
        """Post ``text`` (no image); see :meth:`_post`."""
        return await self._post(client, text, None)

    async def publish_with_image(
        self, client: httpx.AsyncClient, text: str, key: str, image: Image
    ) -> Posted:
        """Post ``text`` with ``image`` and its alt text (M33).

        The image is fitted to ``PLATFORM_LIMITS["bluesky"]`` and uploaded
        with ``com.atproto.repo.uploadBlob`` before the record is written; a
        failure there sends nothing.
        """
        return await self._post(client, text, image)

    async def _upload_blob(
        self, client: httpx.AsyncClient, session: _Session, image: Image
    ) -> dict[str, Any]:
        """An ``app.bsky.embed.images`` embed holding the uploaded image."""
        from autonomedia.media.fit import fit
        from autonomedia.media.limits import PLATFORM_LIMITS

        fitted = await asyncio.to_thread(fit, image.data, PLATFORM_LIMITS["bluesky"])
        response = await self._pds(
            client,
            session,
            "POST",
            "/xrpc/com.atproto.repo.uploadBlob",
            content=fitted.data,
            headers={"Content-Type": fitted.mime},
        )
        blob = check(response, "Bluesky image upload").get("blob")
        if not isinstance(blob, dict):
            raise ApiError("Bluesky image upload: the answer has no blob", None)
        return {
            "$type": EMBED_IMAGES,
            "images": [
                {
                    "alt": image.alt,
                    "image": blob,
                    "aspectRatio": {"width": fitted.width, "height": fitted.height},
                }
            ],
        }

    async def _post(
        self, client: httpx.AsyncClient, text: str, image: Image | None
    ) -> Posted:
        """Post ``text`` as a record through ``com.atproto.repo.createRecord``.

        Links, hashtags and resolvable mentions go in as facets (resolving a
        mention calls the public AppView). A failure while signing in or
        resolving mentions posted nothing (:class:`NotSent`).

        Args:
            client: the HTTP client to send the requests with.
            text: the post text.
            image: the image to upload and embed with its alt text, or ``None``.

        Returns:
            The post with its record key as ``post_id``, the ``at://`` URI as
            ``external_id`` and the bsky.app URL.

        Raises:
            AuthError: the sign-in or the post was refused.
            ApiError: any other error answer, or no record URI in the answer.
        """
        with before_send("Bluesky post (before sending)"):
            session = await self._login(client)
            rich = await facets(client, text)
            embed = await self._upload_blob(client, session, image) if image else None
        record: dict[str, Any] = {
            "$type": POST,
            "text": text,
            "createdAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        if language := post_language(text):
            record["langs"] = [language]
        if rich:
            record["facets"] = rich
        if embed:
            record["embed"] = embed
        response = await self._pds(
            client,
            session,
            "POST",
            "/xrpc/com.atproto.repo.createRecord",
            json={"repo": session.did, "collection": POST, "record": record},
        )
        body = check(response, "Bluesky post")
        uri = str(body.get("uri") or "")
        if not uri.startswith("at://"):
            raise ApiError("Bluesky post: the answer has no record uri", None)
        rkey = uri.rsplit("/", 1)[-1]
        return Posted(
            post_id=rkey,
            url=f"https://bsky.app/profile/{session.handle}/post/{rkey}",
            text=text,
            raw={
                "uri": uri,
                "cid": body.get("cid"),
                "facets": len(rich),
                "image": bool(embed),
            },
            external_id=uri,
        )

    async def fetch(self, client: httpx.AsyncClient, post_id: str) -> str:
        """Read the post's text back with ``com.atproto.repo.getRecord``.

        Args:
            client: the HTTP client to send the requests with.
            post_id: the record key in the account's own repo.

        Raises:
            AuthError: the sign-in was refused.
            ApiError: any other error answer.
        """
        session = await self._login(client)
        pds = session.pds or settings.bluesky_pds_url
        response = await client.get(
            f"{pds}/xrpc/com.atproto.repo.getRecord",
            params={"repo": session.did, "collection": POST, "rkey": post_id},
        )
        value = check(response, "Bluesky read-back").get("value") or {}
        return str(value.get("text") or "") if isinstance(value, dict) else ""

    async def metrics(
        self, client: httpx.AsyncClient, external_ids: list[str]
    ) -> dict[str, Metrics]:
        """Counts from the public AppView; a bare record key is one of ours."""
        if not external_ids:
            return {}
        did = ""
        if any(not i.startswith("at://") for i in external_ids):
            did = (await self._login(client)).did
        uris = {
            (i if i.startswith("at://") else f"at://{did}/{POST}/{i}"): i
            for i in external_ids
        }

        async def read(uri_batch: Sequence[str]) -> list[Any]:
            response = await client.get(
                f"{PUBLIC_API}/xrpc/app.bsky.feed.getPosts",
                params=[("uris", uri) for uri in uri_batch],
            )
            return list(check(response, "Bluesky numbers").get("posts") or [])

        pages = await gather_limited(list(chunked(list(uris), GET_POSTS_BATCH)), read)
        found: dict[str, Metrics] = {}
        for post in (post for page in pages for post in page):
            original = uris.get(str(post.get("uri") or ""))
            if original is not None:
                found[original] = metrics_row(
                    likes=post.get("likeCount"),
                    reposts=post.get("repostCount"),
                    replies=post.get("replyCount"),
                    quotes=post.get("quoteCount"),
                )
        return found

    async def inbox(
        self, client: httpx.AsyncClient, own_ids: list[str]
    ) -> list[InboxItem]:
        """Replies, mentions and quotes from the account's notifications."""
        session = await self._login(client)
        response = await self._pds(
            client,
            session,
            "GET",
            "/xrpc/app.bsky.notification.listNotifications",
            params={"limit": 50},
        )
        items: list[InboxItem] = []
        for note in check(response, "Bluesky notifications").get("notifications") or []:
            reason = note.get("reason")
            if reason not in ("reply", "mention", "quote"):
                continue
            uri = str(note.get("uri") or "")
            author = note.get("author") or {}
            record = note.get("record") or {}
            handle = str(author.get("handle") or "unknown")
            rkey = uri.rsplit("/", 1)[-1]
            parent = None
            if reason == "reply":
                parent = ((record.get("reply") or {}).get("parent") or {}).get("uri")
            elif reason == "quote":
                parent = ((record.get("embed") or {}).get("record") or {}).get("uri")
            items.append(
                InboxItem(
                    external_id=uri,
                    kind=str(reason),
                    author=f"@{handle}",
                    author_name=str(author.get("displayName") or ""),
                    text=str(record.get("text") or ""),
                    url=f"https://bsky.app/profile/{handle}/post/{rkey}",
                    published_at=record.get("createdAt") or note.get("indexedAt"),
                    parent_id=str(parent) if parent else None,
                )
            )
        return items

    async def history(
        self, client: httpx.AsyncClient, since: datetime
    ) -> list[OwnPost]:
        """The account's own posts since ``since``, newest first (M29).

        Reads the public AppView's ``app.bsky.feed.getAuthorFeed`` for the
        session's DID with ``posts_no_replies``; reposts (items with a
        ``reason``) and other authors' posts are skipped. Pages follow
        ``cursor`` until a post is older than ``since`` or
        ``HISTORY_MAX_PAGES`` is read.

        Raises:
            AuthError: the sign-in was refused.
            ApiError: any other error answer.
        """
        session = await self._login(client)
        posts: list[OwnPost] = []
        cursor: str | None = None
        for _ in range(HISTORY_MAX_PAGES):
            params = {
                "actor": session.did,
                "filter": "posts_no_replies",
                "limit": HISTORY_PAGE_SIZE,
            }
            if cursor:
                params["cursor"] = cursor
            response = await client.get(
                f"{PUBLIC_API}/xrpc/app.bsky.feed.getAuthorFeed", params=params
            )
            body = check(response, "Bluesky history")
            for item in body.get("feed") or []:
                if not isinstance(item, dict) or item.get("reason"):
                    continue
                post = _own_post(item.get("post") or {}, session)
                if post is None:
                    continue
                if datetime.fromisoformat(post.posted_at) < since:
                    return posts
                posts.append(post)
            cursor = str(body.get("cursor") or "") or None
            if not cursor:
                break
        return posts


def _own_post(post: dict[str, Any], session: _Session) -> OwnPost | None:
    """One feed post by the session's account as an :class:`OwnPost`."""
    author = post.get("author") or {}
    uri = str(post.get("uri") or "")
    record = post.get("record") or {}
    if not uri or author.get("did") != session.did or not isinstance(record, dict):
        return None
    try:
        posted = datetime.fromisoformat(
            str(record.get("createdAt") or "").replace("Z", "+00:00")
        )
    except ValueError:
        return None
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=UTC)
    text = str(record.get("text") or "")
    rkey = uri.rsplit("/", 1)[-1]
    has_link = bool(_URL.search(text)) or "external" in str(
        (record.get("embed") or {}).get("$type") or ""
    )
    return OwnPost(
        external_id=uri,
        url=f"https://bsky.app/profile/{session.handle}/post/{rkey}",
        text=text,
        posted_at=posted.astimezone(UTC).isoformat(),
        likes=_count(post.get("likeCount")),
        reposts=_count(post.get("repostCount")),
        replies=_count(post.get("replyCount")),
        quotes=_count(post.get("quoteCount")),
        mentions=[f"@{m.group(1)}" for m in _MENTION.finditer(text)],
        tags=[m.group(1) for m in _TAG.finditer(text)],
        has_link=has_link,
    )


def _count(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) else None


CLIENT = BlueskyClient()
