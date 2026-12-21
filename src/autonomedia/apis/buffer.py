"""Buffer's API: post to X, LinkedIn or a Facebook Page through Buffer.

Buffer is an approved partner of those networks and posts through their
official APIs, so the account sees ordinary Buffer use, not automation. Buffer's
personal API key works on every plan, the free one included (3 channels):
create it under Settings > API (publish.buffer.com/settings/api) and put it in
``.env`` as ``BUFFER_API_KEY``. Each Darkwire platform maps to the Buffer
channel of its network; when the account has more than one such channel, name
the one to use in ``BUFFER_CHANNELS`` (``x=<channel id>,linkedin=<channel id>``).

A post is sent with ``mode: shareNow``, so Buffer's queue (10 scheduled posts
per channel on the free plan) never fills: Darkwire's scheduler keeps deciding
when. Buffer sends it in the background; :meth:`BufferClient.publish` waits for
the post to become ``sent`` and reads the network's own post link. A post still
``sending`` after the wait is unclear, never retried blindly.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from typing import Any

import httpx

from autonomedia.apis import (
    ApiError,
    AuthError,
    Image,
    InboxItem,
    Metrics,
    Posted,
    check,
    metrics_row,
)
from autonomedia.apis._http import (
    after_send,
    bearer,
    before_send,
    graphql_data,
    missing_env,
    poll,
)
from autonomedia.core.config import settings

#: Pages of ``first: 50`` sent posts read per metrics check (200 posts).
SENT_POST_PAGES = 4

ENDPOINT = "https://api.buffer.com"
# Darkwire platform -> Buffer ``Service`` enum value.
SERVICES = {
    "x": "twitter",
    "linkedin": "linkedin",
    "facebook_pages": "facebook",
}
LABELS = {
    "x": "X via Buffer",
    "linkedin": "LinkedIn via Buffer",
    "facebook_pages": "Facebook Page via Buffer",
}
# Buffer sends a shareNow post within seconds; wait up to ~45 s for ``sent``.
POLL_INTERVAL = 3.0
POLL_TRIES = 15
AUTH_CODES = {"UNAUTHORIZED", "FORBIDDEN"}
#: Seconds a usable channel lookup is reused (it costs 2+ GraphQL calls).
CHANNEL_CACHE_SECONDS = 600

# (API key hash, platform, BUFFER_CHANNELS choice) -> (looked up at, channel).
_channel_cache: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}

ORGANIZATIONS = "query { account { organizations { id } } }"
CHANNELS = """
query Channels($org: OrganizationId!) {
  channels(input: { organizationId: $org }) {
    id name displayName service isDisconnected isLocked externalLink organizationId
  }
}"""
CREATE_POST = """
mutation Post($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id status text externalLink } }
    ... on MutationError { message }
  }
}"""
POSTS = """
query Sent($input: PostsInput!, $after: String) {
  posts(first: 50, after: $after, input: $input) {
    edges { node { id metrics { type value } } }
    pageInfo { hasNextPage endCursor }
  }
}"""
INBOX = """
query Inbox($input: EngagementInboxByChannelIdsInput!) {
  engagementInboxByChannelIds(first: 50, input: $input) {
    edges { node {
      __typename id publicUrl publishedAt isOwnEngagement
      author { username name }
      ... on Comment { text postId parentId }
      ... on Mention { text }
    } }
  }
}"""
# Buffer's normalised metric types -> Darkwire's names (first match wins).
METRIC_TYPES = {
    "likes": ("reactions", "likes"),
    "reposts": ("reposts", "shares"),
    "replies": ("comments",),
    "quotes": ("quotes",),
    "views": ("views", "impressions"),
}
# Images (M34S2): Buffer copies a public URL into its own storage first.
UPLOADS = "https://uploads.buffer.com/uploads/url"
UPLOAD_WAIT_SECONDS = 30  # ``Prefer: wait=``; a longer job answers 202
ASSET_POLL_TRIES = 5
ASSET_POLL_SECONDS = 5.0
_ASSET_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
READ_POST = """
query Post($id: PostId!) {
  post(input: { id: $id }) { id status text externalLink sentAt error { message } }
}"""


def channel_overrides() -> dict[str, str]:
    """``BUFFER_CHANNELS`` as ``{platform: channel id}``."""
    pairs = (
        item.split("=", 1)
        for item in settings.buffer_channels.split(",")
        if "=" in item
    )
    return {k.strip(): v.strip() for k, v in pairs if k.strip() and v.strip()}


async def call(
    client: httpx.AsyncClient,
    query: str,
    variables: dict[str, Any],
    what: str,
    mutation: str | None = None,
) -> dict[str, Any]:
    """One GraphQL request; the ``data`` object, or the matching error.

    ``mutation`` names a mutation's result field: errors beside a non-null
    result there are not a refusal (see :func:`graphql_data`).
    """
    response = await client.post(
        ENDPOINT,
        headers=bearer(settings.buffer_api_key),
        json={"query": query, "variables": variables},
    )
    if response.status_code == 429:
        wait = response.headers.get("Retry-After", "?")
        raise ApiError(f"{what}: Buffer rate limit reached (retry after {wait} s)", 429)

    def refusal(code: str, message: str) -> ApiError:
        if code in AUTH_CODES:
            return AuthError(f"{what}: Buffer refused the API key ({message})", 401)
        if code == "RATE_LIMIT_EXCEEDED":
            return ApiError(f"{what}: Buffer rate limit reached", 429)
        if code == "NOT_FOUND":
            return ApiError(f"{what}: {message}", 404)
        # UNEXPECTED or unknown: Buffer may or may not have acted.
        return ApiError(f"{what}: {code or 'error'}: {message}", None)

    return graphql_data(response, what, refusal, mutation)


class BufferClient:
    """Buffer GraphQL client for one platform (X, LinkedIn or a Facebook Page)."""

    def __init__(self, platform: str) -> None:
        self.platform = platform
        self.service = SERVICES[platform]
        self.label = LABELS[platform]

    def missing(self) -> str | None:
        """The missing ``.env`` setting (the API key), or ``None``."""
        return missing_env(("BUFFER_API_KEY", settings.buffer_api_key))

    def _cache_key(self) -> tuple[str, str, str]:
        key = hashlib.sha256(settings.buffer_api_key.encode()).hexdigest()[:16]
        return key, self.platform, channel_overrides().get(self.platform, "")

    def forget_channel(self) -> None:
        """Drop the cached channel, so the next use looks it up afresh."""
        _channel_cache.pop(self._cache_key(), None)

    async def channel(
        self, client: httpx.AsyncClient, *, fresh: bool = False
    ) -> dict[str, Any]:
        """This platform's Buffer channel; usable or :class:`AuthError`.

        A usable channel is reused for ``CHANNEL_CACHE_SECONDS`` per API key,
        platform and ``BUFFER_CHANNELS`` choice; ``fresh`` asks Buffer again.
        """
        key = self._cache_key()
        cached = _channel_cache.get(key)
        if (
            cached
            and not fresh
            and time.monotonic() - cached[0] < CHANNEL_CACHE_SECONDS
        ):
            return cached[1]
        chosen = await self._look_up_channel(client)
        _channel_cache[key] = (time.monotonic(), chosen)
        return chosen

    async def _look_up_channel(self, client: httpx.AsyncClient) -> dict[str, Any]:
        data = await call(client, ORGANIZATIONS, {}, "Buffer account")
        orgs = (data.get("account") or {}).get("organizations") or []
        found: list[dict[str, Any]] = []
        for org in orgs:
            listed = await call(client, CHANNELS, {"org": org["id"]}, "Buffer channels")
            found.extend(
                ch
                for ch in listed.get("channels") or []
                if ch.get("service") == self.service
            )
        wanted = channel_overrides().get(self.platform)
        if wanted:
            found = [ch for ch in found if ch.get("id") == wanted]
            if not found:
                raise AuthError(
                    f"Buffer has no {self.service} channel with id {wanted} "
                    "(BUFFER_CHANNELS)"
                )
        if not found:
            raise AuthError(
                f"no {self.service} channel in Buffer: connect it at publish.buffer.com"
            )
        if len(found) > 1:
            ids = ", ".join(f"{ch.get('name')}={ch.get('id')}" for ch in found)
            raise AuthError(
                f"Buffer has {len(found)} {self.service} channels ({ids}); "
                f"choose one in BUFFER_CHANNELS as {self.platform}=<id>"
            )
        chosen = found[0]
        if chosen.get("isDisconnected"):
            raise AuthError(
                f"Buffer's {self.service} channel is disconnected: "
                "reconnect it in Buffer"
            )
        if chosen.get("isLocked"):
            raise AuthError(
                f"Buffer's {self.service} channel is locked "
                "(over the plan's channel limit)"
            )
        return chosen

    def handle(self, channel: dict[str, Any]) -> str:
        """The account name to show for ``channel``: ``@name`` on X."""
        name = str(channel.get("name") or "")
        if self.service == "twitter" and name:
            return f"@{name.lstrip('@')}"
        return str(channel.get("displayName") or name)

    async def verify(self, client: httpx.AsyncClient) -> str:
        """Find this platform's usable Buffer channel afresh; return its handle.

        Raises:
            AuthError: the key was refused, or there is no single connected,
                unlocked channel for this network (see ``BUFFER_CHANNELS``).
            ApiError: any other error answer.
        """
        return self.handle(await self.channel(client, fresh=True))

    async def publish(self, client: httpx.AsyncClient, text: str, key: str) -> Posted:
        """Send ``text`` now; see :meth:`_send`."""
        return await self._send(client, text, None)

    async def publish_with_image(
        self, client: httpx.AsyncClient, text: str, key: str, image: Image
    ) -> Posted:
        """Host ``image`` on Blossom, copy it into Buffer, then post with it (M34S2).

        Buffer takes images only from its own storage: the Blossom URL is
        uploaded with ``POST /uploads/url`` (the key needs ``assets:write``)
        and the post names the asset. Buffer's image input has no alt text.
        A failure before ``createPost`` sends nothing; an error after the
        upload names the blob left public (audit C7).
        """
        from autonomedia.apis import blossom

        with blossom.noting_uploads():
            return await self._send(client, text, image)

    async def _asset(
        self, client: httpx.AsyncClient, channel: dict[str, Any], image: Image
    ) -> str:
        """The Buffer asset id of ``image``, ready to attach."""
        from autonomedia.apis import blossom
        from autonomedia.media.fit import fit
        from autonomedia.media.limits import PLATFORM_LIMITS

        fitted = await asyncio.to_thread(
            fit, image.data, PLATFORM_LIMITS[self.platform]
        )
        blob = await blossom.upload(client, fitted.data, fitted.mime)
        org = str(channel.get("organizationId") or "")
        ext = "jpg" if fitted.mime == "image/jpeg" else fitted.mime.rsplit("/", 1)[-1]
        response = await client.post(
            UPLOADS,
            headers={
                **bearer(settings.buffer_api_key),
                "Prefer": f"wait={UPLOAD_WAIT_SECONDS}",
            },
            json={
                "url": blob.url,
                "metadata": {"name": f"image.{ext}", "organizationId": org},
            },
        )
        if response.status_code in (401, 403):
            raise AuthError(
                "Buffer refused the image upload: the API key needs the "
                "assets:write scope (and assets:read)",
                response.status_code,
            )
        body = check(response, "Buffer image upload")
        asset_id = str(body.get("id") or "")
        if not _ASSET_ID.match(asset_id):
            raise ApiError("Buffer image upload: the answer has no asset id", None)
        if body.get("status") == "failed":
            raise ApiError("Buffer image upload: Buffer could not read the image", 422)
        if body.get("status") != "ready":
            await self._wait_asset(client, org, asset_id)
        return asset_id

    async def _wait_asset(
        self, client: httpx.AsyncClient, org: str, asset_id: str
    ) -> None:
        """Poll the ``assets`` query until the asset is ready (or failed)."""
        # Literals, not variables: the input type's name is not documented.
        # ``json.dumps`` quotes both; the asset id was checked by ``_ASSET_ID``.
        query = (
            f"query {{ assets(input: {{ organizationId: {json.dumps(org)}, "
            f"ids: [{json.dumps(asset_id)}] }}) "
            "{ edges { node { id status } } } }"
        )

        async def ready() -> bool | None:
            data = await call(client, query, {}, "Buffer image status")
            edges = (data.get("assets") or {}).get("edges") or []
            status = str(((edges[0] if edges else {}).get("node") or {}).get("status"))
            if status == "ready":
                return True
            if status == "failed":
                raise ApiError(
                    "Buffer image upload: Buffer could not read the image", 422
                )
            return None

        if not await poll(ready, ASSET_POLL_TRIES, ASSET_POLL_SECONDS):
            raise ApiError("Buffer image upload: still processing; try again", None)

    async def _send(
        self, client: httpx.AsyncClient, text: str, image: Image | None
    ) -> Posted:
        """Send ``text`` now (``createPost`` mutation), then wait for ``sent``.

        Polls the post every ``POLL_INTERVAL`` seconds, ``POLL_TRIES`` times. When
        Buffer reports no link to the network's post, the channel's profile link
        stands in.

        Args:
            client: the HTTP client to send the requests with.
            text: the post text.
            image: an image to host, copy into Buffer and attach, or ``None``.

        Returns:
            The post with Buffer's post id as ``post_id``.

        Raises:
            AuthError: the key or the channel was refused.
            ApiError: the post was refused (422: invalid input, a limit, not found,
                or the network's own refusal), or the answer was unclear (status
                ``None``: an unknown answer, or still not ``sent`` after the wait).
        """
        # Buffer has no idempotency key; ``key`` stays in Darkwire's own record.
        with before_send("Buffer channel lookup"):
            channel = await self.channel(client)
            asset_id = await self._asset(client, channel, image) if image else None
        post_input: dict[str, Any] = {
            "channelId": channel["id"],
            "text": text,
            "schedulingType": "automatic",
            "mode": "shareNow",
            "source": "darkwire",
        }
        if asset_id:
            post_input["assets"] = [{"image": {"id": asset_id}}]
        try:
            data = await call(
                client,
                CREATE_POST,
                {"input": post_input},
                "Buffer post",
                mutation="createPost",
            )
        except ApiError as exc:
            if exc.status is not None and exc.status < 500:
                self.forget_channel()  # the channel may be why it was refused
            raise
        result = data.get("createPost") or {}
        kind = str(result.get("__typename") or "")
        message = str(result.get("message") or "")[:200]
        if kind == "UnauthorizedError":
            self.forget_channel()
            raise AuthError(f"Buffer post: {message or 'unauthorized'}", 401)
        if kind in ("InvalidInputError", "LimitReachedError", "NotFoundError"):
            # Refused before anything was created: nothing was posted. The
            # channel may be gone or locked since it was cached: look it up anew.
            self.forget_channel()
            raise ApiError(f"Buffer post refused ({kind}): {message}", 422)
        if kind != "PostActionSuccess":
            raise ApiError(f"Buffer post: {kind or 'unknown answer'}: {message}", None)
        post = result.get("post") or {}
        post_id = str(post.get("id") or "")
        if not post_id:
            raise ApiError("Buffer post: the answer has no post id", None)
        post = await self._wait_sent(client, post_id, post)
        url = str(post.get("externalLink") or "")
        link_reported = bool(url)
        if not url:
            # Sent, but Buffer gave no link to the post: point at the profile.
            url = str(channel.get("externalLink") or "https://publish.buffer.com")
        return Posted(
            post_id=post_id,
            url=url,
            text=str(post.get("text") or text),
            raw={
                "via": "buffer",
                "buffer_post_id": post_id,
                "channel_id": channel["id"],
                "status": post.get("status"),
                "sent_at": post.get("sentAt"),
                "post_link_reported": link_reported,
            },
        )

    async def _wait_sent(
        self, client: httpx.AsyncClient, post_id: str, post: dict[str, Any]
    ) -> dict[str, Any]:
        latest = {"post": post}

        def settled(current: dict[str, Any]) -> dict[str, Any] | None:
            status = current.get("status")
            if status == "sent":
                return current
            if status == "error":
                reason = str(
                    (current.get("error") or {}).get("message") or "no reason given"
                )
                # Buffer reports the network refused it: nothing was posted.
                raise ApiError(
                    f"{self.service} refused the post via Buffer: {reason}", 422
                )
            return None

        async def read() -> dict[str, Any] | None:
            # The post exists in Buffer: a failed status read is unclear, never
            # "nothing was sent" (audit v2.0 A2).
            with after_send("Buffer post status"):
                data = await call(
                    client, READ_POST, {"id": post_id}, "Buffer post status"
                )
                current = data.get("post") or latest["post"]
            latest["post"] = current
            return settled(current)

        done = settled(post) or await poll(
            read, POLL_TRIES, POLL_INTERVAL, wait_first=True
        )
        if done is not None:
            return done
        post = latest["post"]
        raise ApiError(
            f"Buffer accepted post {post_id} but it is still {post.get('status')!r}; "
            "check Buffer's Sent tab",
            None,
        )

    async def fetch(self, client: httpx.AsyncClient, post_id: str) -> str:
        """Read the post's text back with the ``post`` query.

        Raises:
            AuthError: the key was refused.
            ApiError: any other error answer.
        """
        data = await call(client, READ_POST, {"id": post_id}, "Buffer read-back")
        return str((data.get("post") or {}).get("text") or "")

    async def metrics(
        self, client: httpx.AsyncClient, external_ids: list[str]
    ) -> dict[str, Metrics]:
        """Numbers of this channel's sent posts, read in pages of 50."""
        if not external_ids:
            return {}
        channel = await self.channel(client)
        wanted = set(external_ids)
        found: dict[str, Metrics] = {}
        after: str | None = None
        for _ in range(SENT_POST_PAGES):  # at most 200 sent posts per check
            data = await call(
                client,
                POSTS,
                {
                    "input": {
                        "organizationId": channel["organizationId"],
                        "filter": {"channelIds": [channel["id"]], "status": ["sent"]},
                    },
                    "after": after,
                },
                "Buffer numbers",
            )
            page = data.get("posts") or {}
            for edge in page.get("edges") or []:
                node = edge.get("node") or {}
                if node.get("id") in wanted:
                    found[node["id"]] = to_metrics(node.get("metrics") or [])
            info = page.get("pageInfo") or {}
            if len(found) == len(wanted) or not info.get("hasNextPage"):
                break
            after = info.get("endCursor")
        return found

    async def inbox(
        self, client: httpx.AsyncClient, own_ids: list[str]
    ) -> list[InboxItem]:
        """Comments and mentions on this channel (Buffer's engagement inbox)."""
        channel = await self.channel(client)
        items: list[InboxItem] = []
        for kind in ("comment", "mention"):
            data = await call(
                client,
                INBOX,
                {
                    "input": {
                        "organizationId": channel["organizationId"],
                        "channelIds": [channel["id"]],
                        "engagementType": kind,
                    }
                },
                f"Buffer {kind}s",
            )
            edges = (data.get("engagementInboxByChannelIds") or {}).get("edges") or []
            for edge in edges:
                node = edge.get("node") or {}
                if not node.get("id") or node.get("isOwnEngagement"):
                    continue
                author = node.get("author") or {}
                items.append(
                    InboxItem(
                        external_id=str(node["id"]),
                        kind="reply" if kind == "comment" else "mention",
                        author=f"@{author.get('username') or 'unknown'}",
                        author_name=str(author.get("name") or ""),
                        text=str(node.get("text") or ""),
                        url=str(node.get("publicUrl") or ""),
                        published_at=node.get("publishedAt"),
                        parent_id=node.get("postId") if kind == "comment" else None,
                    )
                )
        return items


def to_metrics(entries: list[dict[str, Any]]) -> Metrics:
    """Buffer's ``{type, value}`` metric list as a Darkwire metrics row."""
    by_type = {str(e.get("type")): e.get("value") for e in entries}
    values: dict[str, Any] = {}
    for name, types in METRIC_TYPES.items():
        for kind in types:
            if by_type.get(kind) is not None:
                values[name] = by_type[kind]
                break
    return metrics_row(**values)


CLIENTS = {platform: BufferClient(platform) for platform in SERVICES}
