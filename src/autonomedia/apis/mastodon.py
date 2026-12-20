"""Mastodon's official API: one access token from the account's own settings.

Create it under Preferences > Development > New application with the scopes
``read:accounts read:statuses read:notifications write:statuses`` and put it
in ``.env`` as ``MASTODON_ACCESS_TOKEN``; the instance is ``MASTODON_URL``.
A post carries an ``Idempotency-Key``, so the same attempt cannot post twice.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from autonomedia.apis import (
    ApiError,
    AuthError,
    InboxItem,
    Metrics,
    OwnPost,
    Posted,
    check,
    check_json,
    metrics_row,
)
from autonomedia.apis._http import bearer, gather_limited, missing_env
from autonomedia.core.config import settings
from autonomedia.research.sources import clean

#: Notifications per inbox read (Mastodon allows up to 80).
INBOX_PAGE_SIZE = "40"
#: Statuses per history page (Mastodon allows up to 40) and the most pages read.
HISTORY_PAGE_SIZE = "40"
HISTORY_MAX_PAGES = 25

_LINK = re.compile(r"https?://", re.IGNORECASE)


def _base() -> str:
    return settings.platform_url("mastodon").rstrip("/")


def _headers(key: str | None = None) -> dict[str, str]:
    headers = bearer(settings.mastodon_access_token)
    if key:
        headers["Idempotency-Key"] = key
    return headers


def plain(html: str) -> str:
    """A status's HTML as plain text, paragraphs kept as blank lines."""
    text = html.replace("</p><p>", "\n\n").replace("<br>", "\n").replace("<br />", "\n")
    return "\n".join(clean(line, 100_000) for line in text.split("\n")).strip()


class MastodonClient:
    """Mastodon REST API client using the ``MASTODON_ACCESS_TOKEN`` bearer token."""

    def missing(self) -> str | None:
        """The missing ``.env`` setting (the access token), or ``None``."""
        return missing_env(("MASTODON_ACCESS_TOKEN", settings.mastodon_access_token))

    async def verify(self, client: httpx.AsyncClient) -> str:
        """Check the token with ``GET /api/v1/accounts/verify_credentials``.

        Args:
            client: the HTTP client to send the request with.

        Returns:
            The full handle, e.g. ``@name@instance``; a local ``acct`` gets the
            configured instance's host appended.

        Raises:
            AuthError: the token was refused, or the answer names no account.
            ApiError: any other error answer.
        """
        response = await client.get(
            f"{_base()}/api/v1/accounts/verify_credentials", headers=_headers()
        )
        account = check(response, "Mastodon sign-in check")
        acct = str(account.get("acct") or "")
        if not acct:
            raise AuthError("Mastodon sign-in check: no account in the answer")
        host = urlsplit(_base()).netloc
        return f"@{acct}" if "@" in acct else f"@{acct}@{host}"

    async def publish(self, client: httpx.AsyncClient, text: str, key: str) -> Posted:
        """Post a public status with ``POST /api/v1/statuses``.

        Args:
            client: the HTTP client to send the request with.
            text: the status text.
            key: sent as the ``Idempotency-Key`` header, so a repeated request
                with the same key does not post twice.

        Returns:
            The posted status: its id, url and content as plain text.

        Raises:
            AuthError: the token was refused.
            ApiError: any other error answer, or an answer without id or url.
        """
        response = await client.post(
            f"{_base()}/api/v1/statuses",
            headers=_headers(key),
            json={"status": text, "visibility": "public"},
        )
        status: dict[str, Any] = check(response, "Mastodon post")
        post_id, url = str(status.get("id") or ""), str(status.get("url") or "")
        if not post_id or not url:
            raise ApiError("Mastodon post: the answer has no id or url", None)
        return Posted(
            post_id=post_id,
            url=url,
            text=plain(str(status.get("content") or "")),
            raw={k: status.get(k) for k in ("id", "url", "created_at", "visibility")},
        )

    async def fetch(self, client: httpx.AsyncClient, post_id: str) -> str:
        """Read a status back (``GET /api/v1/statuses/{id}``) as plain text.

        Raises:
            AuthError: the token was refused.
            ApiError: any other error answer.
        """
        response = await client.get(
            f"{_base()}/api/v1/statuses/{post_id}", headers=_headers()
        )
        return plain(str(check(response, "Mastodon read-back").get("content") or ""))

    async def metrics(
        self, client: httpx.AsyncClient, external_ids: list[str]
    ) -> dict[str, Metrics]:
        """Counts per status, one ``GET /api/v1/statuses/{id}`` each, a few at once.

        Likes are ``favourites_count``, reposts ``reblogs_count``, plus
        ``replies_count`` and ``quotes_count``; there are no views. A status that
        answers 404 (deleted) is left out of the result.

        Args:
            client: the HTTP client to send the requests with.
            external_ids: the status ids to read.

        Returns:
            Metrics keyed by status id.

        Raises:
            AuthError: the token was refused.
            ApiError: any other error answer.
        """

        async def read(status_id: str) -> Metrics | None:
            response = await client.get(
                f"{_base()}/api/v1/statuses/{status_id}", headers=_headers()
            )
            if response.status_code == 404:  # deleted: keep the last reading
                return None
            status = check(response, "Mastodon numbers")
            return metrics_row(
                likes=status.get("favourites_count"),
                reposts=status.get("reblogs_count"),
                replies=status.get("replies_count"),
                quotes=status.get("quotes_count"),
            )

        rows = await gather_limited(external_ids, read)
        return {
            status_id: row
            for status_id, row in zip(external_ids, rows, strict=True)
            if row is not None
        }

    async def inbox(
        self, client: httpx.AsyncClient, own_ids: list[str]
    ) -> list[InboxItem]:
        """Mentions (replies included) and quotes from the notifications."""
        response = await client.get(
            f"{_base()}/api/v1/notifications",
            params=[
                ("types[]", "mention"),
                ("types[]", "quote"),
                ("limit", INBOX_PAGE_SIZE),
            ],
            headers=_headers(),
        )
        items: list[InboxItem] = []
        for note in check_json(response, "Mastodon notifications") or []:
            if not isinstance(note, dict):
                continue
            if note.get("type") not in ("mention", "quote"):
                continue
            status = note.get("status")
            if not isinstance(status, dict) or not status.get("id"):
                continue
            account = status.get("account") or {}
            parent = status.get("in_reply_to_id")
            if note.get("type") == "quote":
                kind = "quote"
                quoted = (status.get("quote") or {}).get("quoted_status") or {}
                parent = quoted.get("id") if isinstance(quoted, dict) else None
            else:
                kind = "reply" if parent else "mention"
            items.append(
                InboxItem(
                    external_id=str(status["id"]),
                    kind=kind,
                    author=f"@{account.get('acct', 'unknown')}",
                    author_name=str(account.get("display_name") or ""),
                    text=plain(str(status.get("content") or "")),
                    url=str(status.get("url") or status.get("uri") or ""),
                    published_at=status.get("created_at"),
                    parent_id=str(parent) if parent else None,
                )
            )
        return items

    async def history(
        self, client: httpx.AsyncClient, since: datetime
    ) -> list[OwnPost]:
        """The account's own statuses since ``since``, newest first (M29).

        Boosts are left out (``exclude_reblogs``); pages follow ``max_id``
        until a status is older than ``since`` or ``HISTORY_MAX_PAGES`` is read.
        A local mention gets the instance host, like :meth:`verify`.

        Raises:
            AuthError: the token was refused.
            ApiError: any other error answer.
        """
        response = await client.get(
            f"{_base()}/api/v1/accounts/verify_credentials", headers=_headers()
        )
        account_id = str(check(response, "Mastodon sign-in check").get("id") or "")
        if not account_id:
            raise AuthError("Mastodon sign-in check: no account in the answer")
        host = urlsplit(_base()).netloc
        posts: list[OwnPost] = []
        max_id: str | None = None
        for _ in range(HISTORY_MAX_PAGES):
            params: list[tuple[str, str | int | float | bool | None]] = [
                ("exclude_reblogs", "true"),
                ("limit", HISTORY_PAGE_SIZE),
            ]
            if max_id:
                params.append(("max_id", max_id))
            response = await client.get(
                f"{_base()}/api/v1/accounts/{account_id}/statuses",
                params=params,
                headers=_headers(),
            )
            page = [
                s
                for s in check_json(response, "Mastodon history") or []
                if isinstance(s, dict)
            ]
            if not page:
                break
            for status in page:
                post = _own_post(status, host)
                if post is None:
                    continue
                if datetime.fromisoformat(post.posted_at) < since:
                    return posts
                posts.append(post)
            max_id = str(page[-1].get("id") or "")
            if not max_id:
                break
        return posts


def _own_post(status: dict[str, Any], host: str) -> OwnPost | None:
    """One status as an :class:`OwnPost`; ``None`` without an id or a date."""
    status_id, created = str(status.get("id") or ""), status.get("created_at")
    if not status_id or not created:
        return None
    try:
        posted = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
    except ValueError:
        return None
    mentions = []
    for mention in status.get("mentions") or []:
        acct = str((mention or {}).get("acct") or "")
        if acct:
            mentions.append(f"@{acct}" if "@" in acct else f"@{acct}@{host}")
    content = str(status.get("content") or "")
    text = plain(content)
    return OwnPost(
        external_id=status_id,
        url=str(status.get("url") or status.get("uri") or ""),
        text=text,
        posted_at=posted.isoformat(),
        likes=_count(status.get("favourites_count")),
        reposts=_count(status.get("reblogs_count")),
        replies=_count(status.get("replies_count")),
        quotes=_count(status.get("quotes_count")),
        mentions=mentions,
        tags=[
            str(t.get("name"))
            for t in status.get("tags") or []
            if isinstance(t, dict) and t.get("name")
        ],
        has_link=bool(status.get("card")) or bool(_LINK.search(text)),
    )


def _count(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) else None


CLIENT = MastodonClient()
