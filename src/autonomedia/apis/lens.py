"""Lens through its official GraphQL API: post, check the session, read back.

Setup is one command, ``autonomedia-ideas lens-login``. With ``--external``
it asks only for the wallet address, prints Lens's sign-in message, and takes
the signature you make in your own wallet: no secret is typed here. Without
it, it asks for the recovery phrase (or private key) of the wallet that owns
or manages your Lens account, typed into a hidden prompt and never stored,
and signs the message itself. Either way it keeps the session tokens in
``runtime/api_tokens/lens.json``
(0600, never in git). The access token lasts 10 minutes and is renewed here
with the refresh token, which lasts 7 days and is replaced on every renewal:
while Darkwire runs (engagement reads every couple of hours), it never
expires. After a week with Darkwire off, run ``lens-login`` again.

Posting needs Lens's *signless* mode on the account (the Lens API as an
account manager, with gas sponsored): then a post is signed and sent by the
API, and no wallet is needed here. Turn it on in your Lens app; a post that
would need a wallet signature is refused before anything is sent.

A post's text is uploaded first to Grove (Lens's storage) as text-only
metadata, then the ``post`` mutation publishes it. ``LENS_APP_ADDRESS``
optionally names your own Lens app; the default is Lens's public app.
"""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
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
    check,
    metrics_row,
    text_facts,
)
from autonomedia.apis._http import (
    after_send,
    bearer,
    before_send,
    graphql_data,
    poll,
    renewal_lock,
)
from autonomedia.apis.token_store import (
    chunked,
    read_private_json,
    update_private_json,
    write_private_json,
)
from autonomedia.core.config import settings

#: Posts per stats request; Lens takes the page size as the word "FIFTY".
STATS_PAGE = 50

API = "https://api.lens.xyz/graphql"
GROVE = "https://api.grove.storage"
CHAIN_ID = 232  # Lens Chain mainnet
# Lens's public app for mainnet, from its authentication docs.
PUBLIC_APP = "0x8A5Cc31180c37078e1EbA2A23c861Acf351a97cE"
WEB = "https://hey.xyz"
METADATA_SCHEMA = "https://json-schemas.lens.dev/posts/text-only/3.0.0.json"
IMAGE_SCHEMA = "https://json-schemas.lens.dev/posts/image/3.0.0.json"
# Lens keeps no hard length limit; drafts are held to Hey's 5000 characters.
LIMIT = 5000
MAX_TAGS = 20
# Renew the access token this long before it runs out.
EARLY = timedelta(seconds=60)
# Lens Chain confirms in a few seconds; indexing follows shortly after.
WAIT_INTERVAL = 2.0
WAIT_TRIES = 20
LOGIN_HINT = "run `autonomedia-ideas lens-login`"
# Lens's sign-in asks where a request comes from; Darkwire runs on this machine.
ORIGIN = "http://localhost"
# GraphQL error codes that say the operation was refused before it ran.
AUTH_CODES = frozenset({"UNAUTHENTICATED", "FORBIDDEN"})
REFUSED_CODES = frozenset(
    {"BAD_USER_INPUT", "GRAPHQL_PARSE_FAILED", "GRAPHQL_VALIDATION_FAILED"}
)

POST_FIELDS = """
  id
  slug
  timestamp
  author { address username { localName } }
  commentOn { id }
  quoteOf { id }
  metadata {
    __typename
    ... on TextOnlyMetadata { content }
    ... on ArticleMetadata { content }
    ... on ImageMetadata { content }
    ... on LinkMetadata { content }
    ... on VideoMetadata { content }
    ... on EmbedMetadata { content }
  }
"""

Q_REFRESH = """
mutation Refresh($request: RefreshRequest!) {
  refresh(request: $request) {
    __typename
    ... on AuthenticationTokens { accessToken refreshToken idToken }
    ... on ForbiddenError { reason }
  }
}
"""
Q_CHALLENGE = """
mutation Challenge($request: ChallengeRequest!) {
  challenge(request: $request) { id text }
}
"""
Q_AUTHENTICATE = """
mutation Authenticate($request: SignedAuthChallenge!) {
  authenticate(request: $request) {
    __typename
    ... on AuthenticationTokens { accessToken refreshToken idToken }
    ... on WrongSignerError { reason }
    ... on ExpiredChallengeError { reason }
    ... on ForbiddenError { reason }
  }
}
"""
Q_ACCOUNTS = """
query Accounts($request: AccountsAvailableRequest!) {
  accountsAvailable(request: $request) {
    items {
      __typename
      ... on AccountOwned { account { address owner username { localName } } }
      ... on AccountManaged { account { address owner username { localName } } }
    }
  }
}
"""
Q_ME = """
query Me {
  me {
    isSignless
    isSponsored
    loggedInAs {
      __typename
      ... on AccountOwned { account { address username { localName } } }
      ... on AccountManaged { account { address username { localName } } }
    }
  }
}
"""
Q_POST = """
mutation Post($request: CreatePostRequest!) {
  post(request: $request) {
    __typename
    ... on PostResponse { hash }
    ... on PostOperationValidationFailed { reason }
    ... on SponsoredTransactionRequest { reason sponsoredReason }
    ... on SelfFundedTransactionRequest { reason selfFundedReason }
    ... on TransactionWillFail { reason }
  }
}
"""
Q_STATUS = """
query Status($request: TransactionStatusRequest!) {
  transactionStatus(request: $request) {
    __typename
    ... on FailedTransactionStatus { reason }
    ... on NotIndexedYetStatus { reason txHasMined }
  }
}
"""
Q_READ = f"""
query Read($request: PostRequest!) {{
  post(request: $request) {{
    __typename
    ... on Post {{ {POST_FIELDS} }}
  }}
}}
"""
#: Own posts per history page and the most pages read (M29S3).
HISTORY_MAX_PAGES = 10
Q_HISTORY = f"""
query History($request: PostsRequest!) {{
  posts(request: $request) {{
    items {{
      __typename
      ... on Post {{
        {POST_FIELDS}
        stats {{
          comments
          reposts
          quotes
          upvotes: reactions(request: {{ type: UPVOTE }})
        }}
      }}
    }}
    pageInfo {{ next }}
  }}
}}
"""
Q_STATS = """
query Stats($request: PostsRequest!) {
  posts(request: $request) {
    items {
      __typename
      ... on Post {
        id
        stats {
          comments
          reposts
          quotes
          upvotes: reactions(request: { type: UPVOTE })
        }
      }
    }
    pageInfo { next }
  }
}
"""
Q_NOTIFICATIONS = f"""
query Notifications($request: NotificationRequest!) {{
  notifications(request: $request) {{
    items {{
      __typename
      ... on CommentNotification {{ id comment {{ {POST_FIELDS} }} }}
      ... on MentionNotification {{ id post {{ {POST_FIELDS} }} }}
      ... on QuoteNotification {{ id quote {{ {POST_FIELDS} }} }}
    }}
  }}
}}
"""


# --- the session tokens ---------------------------------------------------------
def store_path() -> Path:
    """Where the Lens session tokens are kept (beside the database)."""
    return settings.db_path.parent / "api_tokens" / "lens.json"


def read_store() -> dict[str, Any]:
    """The stored Lens session record; empty when there is none."""
    return read_private_json(store_path())


def write_store(data: dict[str, Any]) -> None:
    """Replace the stored Lens session record with ``data``."""
    write_private_json(store_path(), data)


def app_address() -> str:
    """The Lens app to sign in to: ``LENS_APP_ADDRESS`` or Lens's public app."""
    return settings.lens_app_address or PUBLIC_APP


def token_expiry(token: str) -> datetime:
    """When a JWT runs out, from its ``exp`` claim; ``now`` if unreadable."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return datetime.fromtimestamp(int(claims["exp"]), UTC)
    except (IndexError, KeyError, TypeError, ValueError):
        return datetime.now(UTC)


def save_tokens(tokens: dict[str, Any], **identity: Any) -> dict[str, Any]:
    """Store a fresh token pair (plus the account it belongs to).

    Merged into the record as stored now, under the file lock, so a
    concurrent writer's change (the username) is never lost (audit v3.0 B6).
    """
    fresh = {
        **identity,
        "access_token": str(tokens["accessToken"]),
        "refresh_token": str(tokens["refreshToken"]),
        "access_until": token_expiry(str(tokens["accessToken"])).isoformat(),
        "renewed": datetime.now(UTC).isoformat(),
    }
    return update_private_json(store_path(), lambda current: {**current, **fresh})


# --- GraphQL ---------------------------------------------------------------------
async def gql(
    client: httpx.AsyncClient,
    query: str,
    variables: dict[str, Any] | None,
    what: str,
    token: str | None = None,
    *,
    mutation: str | None = None,
) -> dict[str, Any]:
    """The ``data`` of a GraphQL answer, or the matching error.

    A GraphQL error on a query means it was refused (4xx), unless the server
    says it failed inside (then unclear, ``status=None``). A mutation (name its
    result field in ``mutation``) may have run despite an error: only the
    codes that refuse before running are refusals, any other code is unclear,
    and errors beside a non-null result are no refusal at all (audit v2.0 A5).
    """
    headers = {"Origin": ORIGIN, **(bearer(token) if token else {})}
    response = await client.post(
        API, json={"query": query, "variables": variables or {}}, headers=headers
    )

    def refusal(code: str, message: str) -> ApiError:
        if code in AUTH_CODES:
            return AuthError(f"{what}: {message}; {LOGIN_HINT}", 401)
        if code == "INTERNAL_SERVER_ERROR":
            return ApiError(f"{what}: {message}", None)
        if mutation and code not in REFUSED_CODES:
            return ApiError(f"{what}: {code or 'error'}: {message}", None)
        return ApiError(f"{what}: {message}", 400)

    return graphql_data(response, what, refusal, mutation)


async def refresh(client: httpx.AsyncClient, store: dict[str, Any]) -> dict[str, Any]:
    """Renew the session with the stored refresh token and store the new pair.

    Returns:
        The updated session record.

    Raises:
        AuthError: the refresh token was refused or has expired.
        ApiError: any other error answer.
    """
    data = await gql(
        client,
        Q_REFRESH,
        {"request": {"refreshToken": store["refresh_token"]}},
        "Lens session renewal",
        mutation="refresh",
    )
    result = data.get("refresh") or {}
    if result.get("__typename") != "AuthenticationTokens":
        raise AuthError(
            f"Lens session expired ({result.get('reason') or 'refused'}); {LOGIN_HINT}"
        )
    return save_tokens(result)


def _signed_in_store() -> dict[str, Any]:
    store = read_store()
    if not store.get("refresh_token"):
        raise AuthError(f"Lens is not signed in: {LOGIN_HINT}")
    return store


def _renewal_due(store: dict[str, Any]) -> bool:
    until = datetime.fromisoformat(str(store.get("access_until") or "1970-01-01"))
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return datetime.now(UTC) + EARLY >= until


async def access_token(client: httpx.AsyncClient) -> str:
    """A valid access token, renewed through the refresh token when needed.

    One renewal at a time: each one replaces the refresh token, so a second
    caller renewing with the old one would be refused (audit v2.0 B9). A
    caller that waited re-reads the store and uses the token just renewed.
    """
    store = _signed_in_store()
    if _renewal_due(store):
        async with renewal_lock("lens"):
            store = _signed_in_store()
            if _renewal_due(store):
                store = await refresh(client, store)
    return str(store["access_token"])


# --- posts -----------------------------------------------------------------------
def handle(username: Any) -> str:
    """``@localName`` from a Lens ``username`` object; empty when there is none."""
    local = str((username or {}).get("localName") or "")
    return f"@{local}" if local else ""


def post_url(slug: str) -> str:
    """The post's page on hey.xyz."""
    return f"{WEB}/posts/{slug}"


def metadata(
    text: str, key: str, image: dict[str, str] | None = None
) -> dict[str, Any]:
    """Post metadata (Lens metadata standard 3.0.0): text only, or with ``image``.

    The id comes from the attempt key, so a retried upload is the same post.
    ``image`` is the media object (``item``, ``type``, ``altTag``) of an image
    post (M33): its focus is ``IMAGE`` and the text is the caption.
    """
    tags = []
    for word in text.split():
        if word.startswith("#") and len(word) > 1:
            tag = word[1:].strip(".,;:!?").lower()
            if tag and tag not in tags:
                tags.append(tag)
    lens: dict[str, Any] = {
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"darkwire:lens:{key}")),
        "locale": "en",
        "mainContentFocus": "IMAGE" if image else "TEXT_ONLY",
        "content": text,
    }
    if image:
        lens["image"] = image
    if tags:
        lens["tags"] = tags[:MAX_TAGS]
    return {"$schema": IMAGE_SCHEMA if image else METADATA_SCHEMA, "lens": lens}


async def upload_image(client: httpx.AsyncClient, image: Image) -> dict[str, str]:
    """Fit and store ``image`` on Grove; return its Lens media object (M33)."""
    from autonomedia.media.fit import fit
    from autonomedia.media.limits import PLATFORM_LIMITS

    fitted = await asyncio.to_thread(fit, image.data, PLATFORM_LIMITS["lens"])
    response = await client.post(
        f"{GROVE}/",
        params={"chain_id": str(CHAIN_ID)},
        content=fitted.data,
        headers={"Content-Type": fitted.mime},
    )
    body = check(response, "Lens image upload")
    uri = str(body.get("uri") or "")
    if not uri.startswith("lens://"):
        raise ApiError("Lens image upload: the answer has no lens:// URI", 422)
    media = {"item": uri, "type": fitted.mime}
    if image.alt.strip():
        media["altTag"] = image.alt.strip()
    return media


async def upload(client: httpx.AsyncClient, document: dict[str, Any]) -> str:
    """Store the metadata on Grove (immutable); return its ``lens://`` URI."""
    response = await client.post(
        f"{GROVE}/",
        params={"chain_id": str(CHAIN_ID)},
        content=json.dumps(document).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    body = check(response, "Lens storage upload")
    uri = str(body.get("uri") or "")
    if not uri.startswith("lens://"):
        raise ApiError("Lens storage upload: the answer has no lens:// URI", 422)
    return uri


async def read_post(
    client: httpx.AsyncClient, request: dict[str, Any], token: str | None = None
) -> dict[str, Any] | None:
    """Read one post with the ``post`` query (``request`` names it by id or tx hash).

    Returns:
        The post's fields, or ``None`` when the answer is not a ``Post``.

    Raises:
        AuthError: the token was refused.
        ApiError: any other error answer.
    """
    data = await gql(client, Q_READ, {"request": request}, "Lens read-back", token)
    post = data.get("post")
    if not isinstance(post, dict) or post.get("__typename") != "Post":
        return None
    return post


def content(post: dict[str, Any]) -> str:
    """The post's metadata content (its text); empty when there is none."""
    return str((post.get("metadata") or {}).get("content") or "")


async def wait_for(client: httpx.AsyncClient, tx_hash: str, token: str) -> None:
    """Until the transaction is indexed; ``ApiError`` if it failed or stalls."""

    async def indexed() -> bool | None:
        # The post was sent: a failed status read is unclear (audit v2.0 A2).
        with after_send("Lens transaction status"):
            data = await gql(
                client,
                Q_STATUS,
                {"request": {"txHash": tx_hash}},
                "Lens transaction status",
                token,
            )
        state = data.get("transactionStatus") or {}
        kind = state.get("__typename")
        if kind == "FinishedTransactionStatus":
            return True
        if kind == "FailedTransactionStatus":
            raise ApiError(
                f"Lens post failed on chain: {state.get('reason') or 'no reason'}",
                422,
            )
        return None

    if await poll(indexed, WAIT_TRIES, WAIT_INTERVAL):
        return
    raise ApiError(f"Lens post sent (transaction {tx_hash}) but not indexed yet", None)


class LensClient:
    """Lens GraphQL client posting in signless mode with the stored session."""

    def missing(self) -> str | None:
        """``None`` when a Lens session is stored, else how to sign in."""
        if not read_store().get("refresh_token"):
            return f"Lens is not signed in: {LOGIN_HINT}"
        return None

    async def verify(self, client: httpx.AsyncClient) -> str:
        """Check the session with the ``me`` query and store the account's handle.

        Returns:
            The account handle (``@localName``), or its address when it has none.

        Raises:
            AuthError: not signed in, the session was refused, or the account is
                not signless or not sponsored (posting would need a wallet).
            ApiError: any other error answer.
        """
        token = await access_token(client)
        data = await gql(client, Q_ME, None, "Lens session", token)
        me = data.get("me") or {}
        account = (me.get("loggedInAs") or {}).get("account") or {}
        name = handle(account.get("username")) or str(account.get("address") or "")
        if not me.get("isSignless"):
            raise AuthError(
                f"Lens {name}: signless is off, so every post would need a wallet "
                "signature; turn on signless in your Lens app"
            )
        if not me.get("isSponsored"):
            raise AuthError(
                f"Lens {name}: signed in, but posts are not sponsored: the Lens app "
                f"it signs in through ({app_address()}) pays no fees, and Darkwire "
                "cannot pay them. Signing in again does not help"
            )
        update_private_json(
            store_path(),
            lambda current: {**current, "username": name} if current else None,
        )
        return name

    async def publish(self, client: httpx.AsyncClient, text: str, key: str) -> Posted:
        """Post ``text`` (no image); see :meth:`_post`."""
        return await self._post(client, text, key, None)

    async def publish_with_image(
        self, client: httpx.AsyncClient, text: str, key: str, image: Image
    ) -> Posted:
        """Post ``text`` with ``image`` (M33): the image goes to Grove first and
        the metadata names it with its alt text; a failed upload sends nothing."""
        return await self._post(client, text, key, image)

    async def _post(
        self, client: httpx.AsyncClient, text: str, key: str, image: Image | None
    ) -> Posted:
        """Upload ``text`` to Grove, then publish it with the ``post`` mutation.

        Waits for the transaction to be indexed and reads the post back by its
        transaction hash, polling up to ``WAIT_TRIES`` times each.

        Args:
            client: the HTTP client to send the requests with.
            text: the post text, at most ``LIMIT`` characters.
            key: seeds the metadata id, so a retried upload is the same document.
            image: an image to store on Grove and name in the metadata, or ``None``.

        Returns:
            The post, with its Lens post id as ``post_id`` and ``external_id``.

        Raises:
            AuthError: not signed in or the session was refused, or the post
                would need a wallet signature (nothing sent).
            ApiError: the text is too long, the upload or post was refused, or the
                transaction failed (422); or the post was sent but is not indexed
                or readable yet (status ``None``).
        """
        if len(text) > LIMIT:
            raise ApiError(
                f"Lens post: {len(text)} characters, the limit is {LIMIT}", 422
            )
        with before_send("Lens post (before sending)"):
            token = await access_token(client)
            media = await upload_image(client, image) if image else None
            uri = await upload(client, metadata(text, key, media))
        data = await gql(
            client,
            Q_POST,
            {"request": {"contentUri": uri}},
            "Lens post",
            token,
            mutation="post",
        )
        result = data.get("post") or {}
        kind = result.get("__typename")
        reason = str(result.get("reason") or "")
        if kind in ("SponsoredTransactionRequest", "SelfFundedTransactionRequest"):
            # Lens hands the transaction back for a wallet to sign: nothing sent.
            raise AuthError(
                "Lens post needs a wallet signature "
                f"({result.get('sponsoredReason') or result.get('selfFundedReason')}: "
                f"{reason}); turn on signless in your Lens app. Nothing was sent."
            )
        if kind != "PostResponse" or not result.get("hash"):
            raise ApiError(f"Lens post refused: {reason or kind}", 422)
        tx_hash = str(result["hash"])
        await wait_for(client, tx_hash, token)

        async def readable() -> dict[str, Any] | None:
            try:
                with after_send("Lens read-back"):
                    return await read_post(client, {"txHash": tx_hash}, token) or None
            except ApiError:
                return None  # Lens errors on a hash it has not indexed yet

        post = await poll(readable, WAIT_TRIES, WAIT_INTERVAL)
        if not post:
            raise ApiError(
                f"Lens post indexed (transaction {tx_hash}) but not readable yet",
                None,
            )
        post_id = str(post["id"])
        return Posted(
            post_id=post_id,
            url=post_url(str(post.get("slug") or post_id)),
            text=content(post) or text,
            raw={"hash": tx_hash, "id": post_id, "slug": post.get("slug"), "uri": uri},
            external_id=post_id,
        )

    async def fetch(self, client: httpx.AsyncClient, post_id: str) -> str:
        """Read the post's text back by post id (no session needed).

        Raises:
            ApiError: the post was not found (404), or any other error answer.
        """
        post = await read_post(client, {"post": post_id})
        if not post:
            raise ApiError(f"Lens read-back: post {post_id} not found", 404)
        return content(post)

    async def metrics(
        self, client: httpx.AsyncClient, external_ids: list[str]
    ) -> dict[str, Metrics]:
        """Counts per post from the ``posts`` query, ``STATS_PAGE`` ids per request.

        Likes are upvote reactions, reposts ``reposts``, replies ``comments``,
        quotes ``quotes``; views are ``None``. No session is needed.

        Args:
            client: the HTTP client to send the requests with.
            external_ids: the Lens post ids to read.

        Returns:
            Metrics keyed by post id.

        Raises:
            ApiError: an error answer.
        """
        found: dict[str, Metrics] = {}
        for chunk in chunked(external_ids, STATS_PAGE):
            data = await gql(
                client,
                Q_STATS,
                {"request": {"filter": {"posts": chunk}, "pageSize": "FIFTY"}},
                "Lens numbers",
            )
            for post in (data.get("posts") or {}).get("items") or []:
                if post.get("__typename") != "Post":
                    continue
                stats = post.get("stats") or {}
                found[str(post["id"])] = metrics_row(
                    likes=stats.get("upvotes"),
                    reposts=stats.get("reposts"),
                    replies=stats.get("comments"),
                    quotes=stats.get("quotes"),
                )
        return found

    async def inbox(
        self, client: httpx.AsyncClient, own_ids: list[str]
    ) -> list[InboxItem]:
        """Comments, mentions and quotes from the account's notifications."""
        token = await access_token(client)
        data = await gql(
            client,
            Q_NOTIFICATIONS,
            {
                "request": {
                    "filter": {
                        "notificationTypes": ["COMMENTED", "MENTIONED", "QUOTED"],
                        "includeLowScore": False,
                        "timeBasedAggregation": False,
                    },
                    "orderBy": "DEFAULT",
                }
            },
            "Lens notifications",
            token,
        )
        items: list[InboxItem] = []
        kinds = {
            "CommentNotification": ("reply", "comment"),
            "MentionNotification": ("mention", "post"),
            "QuoteNotification": ("quote", "quote"),
        }
        for note in (data.get("notifications") or {}).get("items") or []:
            kind, field = kinds.get(str(note.get("__typename")), (None, ""))
            post = note.get(field) if kind else None
            if not kind or not isinstance(post, dict) or not post.get("id"):
                continue
            author = post.get("author") or {}
            parent = None
            if kind == "reply":
                parent = (post.get("commentOn") or {}).get("id")
            elif kind == "quote":
                parent = (post.get("quoteOf") or {}).get("id")
            items.append(
                InboxItem(
                    external_id=str(post["id"]),
                    kind=kind,
                    author=handle(author.get("username"))
                    or str(author.get("address") or "unknown"),
                    text=content(post),
                    url=post_url(str(post.get("slug") or post["id"])),
                    published_at=post.get("timestamp"),
                    parent_id=str(parent) if parent else None,
                )
            )
        return items

    async def history(
        self, client: httpx.AsyncClient, since: datetime
    ) -> list[OwnPost]:
        """The account's own posts since ``since``, newest first (M29S3).

        The ``posts`` query filtered by the signed-in account as author, with
        stats, paging with ``pageInfo.next``. Comments and quotes of others'
        posts are left out (``commentOn``).

        Raises:
            AuthError: not signed in, or the session was refused.
            ApiError: any other error answer.
        """
        token = await access_token(client)
        me = await gql(client, Q_ME, None, "Lens session", token)
        account = ((me.get("me") or {}).get("loggedInAs") or {}).get("account") or {}
        address = str(account.get("address") or "")
        if not address:
            raise AuthError("Lens history: no signed-in account")
        posts: list[OwnPost] = []
        request: dict[str, Any] = {
            "filter": {"authors": [address]},
            "pageSize": "FIFTY",
        }
        for _ in range(HISTORY_MAX_PAGES):
            data = await gql(client, Q_HISTORY, {"request": request}, "Lens history")
            page = data.get("posts") or {}
            for post in page.get("items") or []:
                if post.get("__typename") != "Post" or post.get("commentOn"):
                    continue
                try:
                    posted = datetime.fromisoformat(
                        str(post.get("timestamp") or "").replace("Z", "+00:00")
                    )
                except ValueError:
                    continue
                if posted.tzinfo is None:
                    posted = posted.replace(tzinfo=UTC)
                if posted < since:
                    return posts
                text = str((post.get("metadata") or {}).get("content") or "")
                mentions, tags, link = text_facts(text)
                stats = post.get("stats") or {}
                posts.append(
                    OwnPost(
                        external_id=str(post["id"]),
                        url=post_url(str(post.get("slug") or post["id"])),
                        text=text,
                        posted_at=posted.astimezone(UTC).isoformat(),
                        likes=_count(stats.get("upvotes")),
                        reposts=_count(stats.get("reposts")),
                        replies=_count(stats.get("comments")),
                        quotes=_count(stats.get("quotes")),
                        mentions=mentions,
                        tags=tags,
                        has_link=link,
                    )
                )
            cursor = (page.get("pageInfo") or {}).get("next")
            if not cursor:
                break
            request = {**request, "cursor": cursor}
        return posts


# --- one-time sign-in (``autonomedia-ideas lens-login``) ------------------------
def wallet_key(secret: str, path: str) -> Any:
    """The wallet behind a recovery phrase or a hex private key.

    ``ValueError`` if it is neither; the error never repeats the secret.
    """
    from eth_account import Account

    value = secret.strip()
    if not value:
        raise ValueError("nothing was entered")
    hex_part = value.removeprefix("0x")
    if " " not in value and len(hex_part) == 64:
        try:
            return Account.from_key(bytes.fromhex(hex_part))
        except ValueError:
            raise ValueError("that is not a valid private key") from None
    words = value.split()
    if len(words) not in (12, 15, 18, 21, 24):
        raise ValueError(
            f"a recovery phrase has 12 or 24 words; this one has {len(words)}"
        )
    Account.enable_unaudited_hdwallet_features()
    try:
        return Account.from_mnemonic(" ".join(words), account_path=path)
    except Exception:  # noqa: BLE001 - eth-account's errors echo the words
        raise ValueError(
            "that is not a valid recovery phrase (check the spelling and order)"
        ) from None


def sign_challenge(wallet: Any, text: str) -> str:
    """EIP-191 ``personal_sign`` of Lens's challenge text."""
    from eth_account import Account
    from eth_account.messages import encode_defunct

    signed = Account.sign_message(encode_defunct(text=text), private_key=wallet.key)
    return "0x" + str(signed.signature.hex()).removeprefix("0x")


async def accounts(client: httpx.AsyncClient, owner: str) -> list[dict[str, Any]]:
    """The Lens accounts a wallet owns or manages."""
    data = await gql(
        client,
        Q_ACCOUNTS,
        {
            "request": {
                "managedBy": owner,
                "includeOwned": True,
                "hiddenFilter": "NONE_HIDDEN",
                "pageSize": "TEN",
            }
        },
        "Lens accounts",
    )
    found = []
    for item in (data.get("accountsAvailable") or {}).get("items") or []:
        account = item.get("account") or {}
        if account.get("address"):
            found.append(
                {
                    "address": str(account["address"]),
                    "owner": str(account.get("owner") or ""),
                    "handle": handle(account.get("username")),
                    "owned": item.get("__typename") == "AccountOwned",
                }
            )
    return found


async def challenge(
    client: httpx.AsyncClient, signer: str, account: dict[str, Any]
) -> dict[str, str]:
    """Ask Lens for the sign-in message ``signer`` must sign for ``account``.

    Returns ``{"id", "text"}``. ``text`` is a Sign-In with Ethereum message:
    signing it proves the address, and it cannot move funds or approve
    anything. ``signer`` is the account's owner or one of its managers.
    """
    app = app_address()
    role = (
        {
            "accountOwner": {
                "app": app,
                "account": account["address"],
                "owner": signer,
            }
        }
        if account["owned"]
        else {
            "accountManager": {
                "app": app,
                "account": account["address"],
                "manager": signer,
            }
        }
    )
    found = (
        await gql(
            client,
            Q_CHALLENGE,
            {"request": role},
            "Lens sign-in challenge",
            mutation="challenge",
        )
    ).get("challenge") or {}
    if not found.get("id") or not found.get("text"):
        raise ApiError("Lens sign-in challenge: no challenge in the answer", None)
    return {"id": str(found["id"]), "text": str(found["text"])}


def signer_of(text: str, signature: str) -> str:
    """The address that produced ``signature`` over ``text`` (EIP-191).

    ``ValueError`` when the signature is malformed.
    """
    from eth_account import Account
    from eth_account.messages import encode_defunct

    value = signature.strip()
    if not value.startswith("0x"):
        value = "0x" + value
    try:
        return str(Account.recover_message(encode_defunct(text=text), signature=value))
    except Exception:  # noqa: BLE001 - eth-account raises several kinds
        raise ValueError("that is not a valid message signature") from None


async def authenticate(
    client: httpx.AsyncClient,
    challenge_id: str,
    signature: str,
    account: dict[str, Any],
) -> dict[str, Any]:
    """Trade a signed challenge for session tokens; store and return them."""
    result = (
        await gql(
            client,
            Q_AUTHENTICATE,
            {"request": {"id": challenge_id, "signature": signature}},
            "Lens sign-in",
            mutation="authenticate",
        )
    ).get("authenticate") or {}
    if result.get("__typename") != "AuthenticationTokens":
        raise AuthError(
            f"Lens sign-in refused: {result.get('reason') or result.get('__typename')}"
        )
    return save_tokens(
        result,
        account=account["address"],
        username=account["handle"],
        app=app_address(),
    )


async def login(
    client: httpx.AsyncClient, wallet: Any, account: dict[str, Any]
) -> dict[str, Any]:
    """Sign in to ``account`` with a local ``wallet``; store and return the session."""
    found = await challenge(client, wallet.address, account)
    signature = sign_challenge(wallet, found["text"])
    return await authenticate(client, found["id"], signature, account)


def _count(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) else None


CLIENT = LensClient()
