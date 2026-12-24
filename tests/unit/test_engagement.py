"""Engagement: numbers per published post and the replies inbox, read through APIs.

Every request goes to an ``httpx.MockTransport``: nothing reaches a platform.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from autonomedia.apis import bluesky, buffer, threads
from autonomedia.core import jobs
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    finish_publish_attempt,
    get_pool,
    init_db,
    runtime_flag,
    save_content,
    store_idea,
)
from autonomedia.core.status import PUBLISHED
from autonomedia.engagement import collect, store
from autonomedia.web.app import app


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    init_db()
    for name in (
        "MASTODON_ACCESS_TOKEN",
        "BLUESKY_HANDLE",
        "BLUESKY_APP_PASSWORD",
        "THREADS_ACCESS_TOKEN",
        "THREADS_APP_SECRET",
        "BUFFER_API_KEY",
        "BUFFER_CHANNELS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MASTODON_URL", "https://social.example")
    monkeypatch.setattr(threads, "store_path", lambda: tmp_path / "threads.json")
    bluesky._session.clear()


def _published(platform: str, url: str, external_id: str | None = None) -> int:
    idea_id = store_idea("topic", "Base.", [platform])
    content_id = save_content(idea_id, platform, f"Body for {platform}")["id"]
    approve_content(content_id)
    attempt = claim_content_for_publish(content_id)
    assert attempt is not None
    finish_publish_attempt(
        attempt, content_id, PUBLISHED, url=url, external_id=external_id
    )
    return attempt


def _transport(routes: dict[str, Any]):
    """Answer by the first route key found in the request URL; record requests."""
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        url = str(request.url)
        for key, answer in routes.items():
            if key in url:
                return answer(request) if callable(answer) else answer
        return httpx.Response(404, json={})

    return httpx.MockTransport(route), seen


def _read_before(platform: str) -> None:
    """Pretend the platform was read once already, so new items count unread."""
    stale = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    store.record_sync(platform, {"at": stale, "errors": []})
    store.mark_inbox_read(platform)


def _metrics(history_id: int) -> dict[str, Any] | None:
    row = (
        get_pool()
        .execute("SELECT * FROM post_metrics WHERE history_id = ?", (history_id,))
        .fetchone()
    )
    return dict(row) if row else None


# Fixed dates would stop counting as new after store.NEW_DAYS.
RECENT = (datetime.now(UTC) - timedelta(days=1)).isoformat()


# --- Mastodon --------------------------------------------------------------------
MASTODON_STATUS = {
    "id": "111",
    "favourites_count": 5,
    "reblogs_count": 2,
    "replies_count": 1,
}
MASTODON_NOTES = [
    {
        "type": "mention",
        "status": {
            "id": "900",
            "in_reply_to_id": "111",
            "content": "<p>Nice post!</p>",
            "url": "https://social.example/@ann/900",
            "created_at": RECENT,
            "account": {"acct": "ann@else.social", "display_name": "Ann"},
        },
    },
    {
        "type": "mention",
        "status": {
            "id": "901",
            "in_reply_to_id": None,
            "content": "<p>hey @me</p>",
            "url": "https://social.example/@bob/901",
            "account": {"acct": "bob", "display_name": ""},
        },
    },
    {"type": "favourite", "status": {"id": "902"}},
]


def _mastodon_routes() -> dict[str, Any]:
    return {
        "/api/v1/statuses/111": httpx.Response(200, json=MASTODON_STATUS),
        "/api/v1/notifications": httpx.Response(200, json=MASTODON_NOTES),
    }


def test_mastodon_numbers_and_inbox_are_stored_against_the_post(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    history = _published("mastodon", "https://social.example/@me/111", "111")
    transport, seen = _transport(_mastodon_routes())

    result = asyncio.run(collect.sync("mastodon", transport_override=transport))

    assert (
        result["errors"] == [] and result["metrics"] == 1 and result["inbox_new"] == 2
    )
    numbers = _metrics(history)
    assert numbers is not None
    assert (numbers["likes"], numbers["reposts"], numbers["replies"]) == (5, 2, 1)
    assert numbers["views"] is None
    items = {i["external_id"]: i for i in store.inbox()}
    assert items["900"]["kind"] == "reply" and items["900"]["history_id"] == history
    assert (
        items["900"]["text"] == "Nice post!"
        and items["900"]["author"] == "@ann@else.social"
    )
    assert items["901"]["kind"] == "mention" and items["901"]["history_id"] is None
    note_request = next(r for r in seen if "/notifications" in str(r.url))
    assert note_request.url.params.get_list("types[]") == ["mention", "quote"]


def test_the_first_read_stores_the_backlog_as_read(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    _published("mastodon", "https://social.example/@me/111", "111")
    transport, _ = _transport(_mastodon_routes())

    first = asyncio.run(collect.sync("mastodon", transport_override=transport))

    assert first["inbox_new"] == 2 and first["backlog"] is True
    assert store.unread_count() == 0  # seen on the platform already


def test_a_failed_first_inbox_read_leaves_the_backlog_for_the_next(monkeypatch):
    """Audit v2.0 B16: only a successful inbox read ends the first read."""
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    _published("mastodon", "https://social.example/@me/111", "111")
    broken, _ = _transport(
        {**_mastodon_routes(), "/api/v1/notifications": httpx.Response(502)}
    )
    failed = asyncio.run(collect.sync("mastodon", transport_override=broken))
    assert failed["inbox_new"] is None and failed["errors"]

    transport, _ = _transport(_mastodon_routes())
    first = asyncio.run(collect.sync("mastodon", transport_override=transport))

    assert first["inbox_new"] == 2 and first["backlog"] is True
    assert store.unread_count() == 0


def test_a_sync_stored_before_the_marker_still_counts(monkeypatch):
    stale = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    store.record_sync("mastodon", {"at": stale, "inbox_new": 0, "errors": []})
    assert store.inbox_read_before("mastodon")
    store.record_sync("bluesky", {"at": stale, "inbox_new": None, "errors": ["x"]})
    assert not store.inbox_read_before("bluesky")


def test_a_later_read_adds_only_new_items_unread(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    _published("mastodon", "https://social.example/@me/111", "111")
    _read_before("mastodon")
    transport, _ = _transport(_mastodon_routes())
    asyncio.run(collect.sync("mastodon", transport_override=transport))
    assert len(store.mark_read()) == 2

    again = asyncio.run(collect.sync("mastodon", transport_override=transport))

    assert again["inbox_new"] == 0 and again["backlog"] is False
    assert store.unread_count() == 0


def test_an_older_post_without_an_id_is_found_from_its_link(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    history = _published("mastodon", "https://social.example/@me/111")
    transport, _ = _transport(_mastodon_routes())
    asyncio.run(collect.sync("mastodon", transport_override=transport))
    assert _metrics(history)["likes"] == 5


def test_derive_id_rules(monkeypatch):
    monkeypatch.setenv("BLUESKY_HANDLE", "me.bsky.social")
    assert collect.derive_id("mastodon", "https://m.example/@me/42") == "42"
    assert collect.derive_id("mastodon", "https://m.example/@me") is None
    own = "https://bsky.app/profile/me.bsky.social/post/3abc"
    other = "https://bsky.app/profile/else.bsky.social/post/3abc"
    assert collect.derive_id("bluesky", own) == "3abc"
    assert collect.derive_id("bluesky", other) is None
    assert collect.derive_id("x", "https://x.com/me/status/1") is None


def test_a_failed_step_is_recorded_and_the_other_still_runs(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    history = _published("mastodon", "https://social.example/@me/111", "111")
    transport, _ = _transport(
        {
            "/api/v1/statuses/111": httpx.Response(200, json=MASTODON_STATUS),
            "/api/v1/notifications": httpx.Response(403, json={"error": "scope"}),
        }
    )
    result = asyncio.run(collect.sync("mastodon", transport_override=transport))
    assert _metrics(history)["likes"] == 5
    assert result["inbox_new"] is None
    assert result["errors"] and result["errors"][0].startswith("inbox: refused")
    # Reading never halts publishing.
    assert runtime_flag("halt:mastodon") in (None, "")
    assert store.last_sync("mastodon")["errors"] == result["errors"]


# --- Bluesky ---------------------------------------------------------------------
def test_bluesky_numbers_from_the_appview_and_notifications(monkeypatch):
    monkeypatch.setenv("BLUESKY_HANDLE", "me.bsky.social")
    monkeypatch.setenv("BLUESKY_APP_PASSWORD", "app-pass")
    new = _published(
        "bluesky",
        "https://bsky.app/profile/me.bsky.social/post/3new",
        "at://did:plc:me/app.bsky.feed.post/3new",
    )
    old = _published("bluesky", "https://bsky.app/profile/me.bsky.social/post/3old")

    def posts(request: httpx.Request) -> httpx.Response:
        uris = request.url.params.get_list("uris")
        return httpx.Response(
            200,
            json={
                "posts": [
                    {
                        "uri": u,
                        "likeCount": 3,
                        "repostCount": 1,
                        "replyCount": 2,
                        "quoteCount": 0,
                    }
                    for u in uris
                ]
            },
        )

    notes = {
        "notifications": [
            {
                "reason": "reply",
                "uri": "at://did:plc:ann/app.bsky.feed.post/r1",
                "author": {"handle": "ann.bsky.social", "displayName": "Ann"},
                "record": {
                    "text": "agreed",
                    "createdAt": "2026-12-18T10:00:00Z",
                    "reply": {
                        "parent": {"uri": "at://did:plc:me/app.bsky.feed.post/3new"}
                    },
                },
            },
            {"reason": "like", "uri": "at://x/y/z", "author": {}, "record": {}},
        ]
    }
    transport, seen = _transport(
        {
            "createSession": httpx.Response(
                200,
                json={
                    "did": "did:plc:me",
                    "handle": "me.bsky.social",
                    "accessJwt": "jwt",
                },
            ),
            "app.bsky.feed.getPosts": posts,
            "listNotifications": httpx.Response(200, json=notes),
        }
    )
    result = asyncio.run(collect.sync("bluesky", transport_override=transport))

    assert result["errors"] == [] and result["metrics"] == 2
    assert _metrics(new)["quotes"] == 0 and _metrics(old)["likes"] == 3
    asked = next(r for r in seen if "getPosts" in str(r.url)).url.params.get_list(
        "uris"
    )
    assert "at://did:plc:me/app.bsky.feed.post/3old" in asked
    [item] = store.inbox()
    assert item["kind"] == "reply" and item["history_id"] == new
    assert item["url"] == "https://bsky.app/profile/ann.bsky.social/post/r1"


# --- Threads ---------------------------------------------------------------------
def test_threads_insights_and_replies(monkeypatch):
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "tok")
    history = _published("threads", "https://www.threads.com/@me/post/abc", "m-1")
    insights = {
        "data": [
            {"name": "views", "values": [{"value": 120}]},
            {"name": "likes", "total_value": {"value": 7}},
            {"name": "replies", "total_value": {"value": 1}},
            {"name": "reposts", "total_value": {"value": 0}},
            {"name": "quotes", "total_value": {"value": 0}},
        ]
    }
    replies = {
        "data": [
            {
                "id": "rep-1",
                "text": "great",
                "username": "ann",
                "permalink": "https://www.threads.com/@ann/post/x",
                "timestamp": "2026-12-18T11:00:00+0000",
            }
        ]
    }
    transport, _ = _transport(
        {
            "/m-1/insights": httpx.Response(200, json=insights),
            "/m-1/replies": httpx.Response(200, json=replies),
        }
    )
    result = asyncio.run(collect.sync("threads", transport_override=transport))
    assert result["errors"] == []
    numbers = _metrics(history)
    assert (numbers["views"], numbers["likes"], numbers["replies"]) == (120, 7, 1)
    [item] = store.inbox()
    assert item["author"] == "@ann" and item["history_id"] == history


def test_threads_missing_insights_permission_is_explained(monkeypatch):
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "tok")
    _published("threads", "https://www.threads.com/@me/post/abc", "m-1")
    denied = httpx.Response(403, json={"error": {"message": "permission", "code": 10}})
    transport, _ = _transport(
        {
            "/m-1/insights": denied,
            "/m-1/replies": httpx.Response(200, json={"data": []}),
        }
    )
    result = asyncio.run(collect.sync("threads", transport_override=transport))
    assert result["inbox_new"] == 0
    assert "numbers: refused" in result["errors"][0]
    assert "permissions" in result["errors"][0]


# --- Buffer ----------------------------------------------------------------------
CHANNEL = {
    "id": "ch-x",
    "name": "me",
    "displayName": "Me",
    "service": "twitter",
    "isDisconnected": False,
    "isLocked": False,
    "externalLink": "https://x.com/me",
    "organizationId": "org-1",
}


def test_buffer_numbers_and_comments(monkeypatch):
    monkeypatch.setenv("BUFFER_API_KEY", "key")
    history = _published("x", "https://x.com/me/status/1", "bp-1")

    def graphql(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        query = body["query"]
        if "organizations" in query:
            data: dict[str, Any] = {"account": {"organizations": [{"id": "org-1"}]}}
        elif "channels(" in query:
            data = {"channels": [CHANNEL]}
        elif "posts(" in query:
            assert body["variables"]["input"]["filter"]["channelIds"] == ["ch-x"]
            data = {
                "posts": {
                    "edges": [
                        {
                            "node": {
                                "id": "bp-1",
                                "metrics": [
                                    {"type": "reactions", "value": 9},
                                    {"type": "reposts", "value": 2},
                                    {"type": "comments", "value": 1},
                                    {"type": "impressions", "value": 300},
                                ],
                            }
                        }
                    ],
                    "pageInfo": {"hasNextPage": False},
                }
            }
        else:
            kind = body["variables"]["input"]["engagementType"]
            nodes = (
                [
                    {
                        "__typename": "Comment",
                        "id": "e-1",
                        "text": "nice",
                        "postId": "bp-1",
                        "publicUrl": "https://x.com/ann/status/9",
                        "publishedAt": "2026-12-18T12:00:00Z",
                        "isOwnEngagement": False,
                        "author": {"username": "ann", "name": "Ann"},
                    },
                    {
                        "__typename": "Comment",
                        "id": "e-2",
                        "text": "my own reply",
                        "postId": "bp-1",
                        "publicUrl": "",
                        "isOwnEngagement": True,
                        "author": {"username": "me"},
                    },
                ]
                if kind == "comment"
                else []
            )
            data = {
                "engagementInboxByChannelIds": {"edges": [{"node": n} for n in nodes]}
            }
        return httpx.Response(200, json={"data": data})

    transport, _ = _transport({"api.buffer.com": graphql})
    result = asyncio.run(collect.sync("x", transport_override=transport))
    assert result["errors"] == []
    numbers = _metrics(history)
    assert (
        numbers["likes"],
        numbers["reposts"],
        numbers["replies"],
        numbers["views"],
    ) == (
        9,
        2,
        1,
        300,
    )
    [item] = store.inbox()
    assert item["external_id"] == "e-1" and item["history_id"] == history
    assert item["kind"] == "reply"


def test_buffer_to_metrics_prefers_views_over_impressions():
    row = buffer.to_metrics(
        [{"type": "impressions", "value": 10}, {"type": "views", "value": 4}]
    )
    assert row["views"] == 4 and row["likes"] is None


# --- jobs, publish and the API ---------------------------------------------------
def test_plan_queues_each_platform_once_and_respects_zero(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    assert collect.platforms() == ["mastodon"]
    assert collect.plan() == {"queued": 1}
    assert collect.plan() == {"queued": 0}  # already queued
    store.record_sync("mastodon", {"at": datetime.now(UTC).isoformat(), "errors": []})
    for job in jobs.active(collect.JOB_KIND):
        jobs.finish(job["id"])
    assert collect.plan() == {"queued": 0}  # read recently
    stale = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    store.record_sync("mastodon", {"at": stale, "errors": []})
    registry.save({"engagement_interval_minutes": 0})
    assert collect.plan() == {"queued": 0}


def test_publish_records_the_platform_post_id():
    history = _published("mastodon", "https://m/@me/5", "5")
    row = (
        get_pool()
        .execute("SELECT external_id FROM post_history WHERE id = ?", (history,))
        .fetchone()
    )
    assert row[0] == "5"


def test_api_endpoints(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    history = _published("mastodon", "https://social.example/@me/111", "111")
    _read_before("mastodon")
    transport, _ = _transport(_mastodon_routes())
    asyncio.run(collect.sync("mastodon", transport_override=transport))
    client = TestClient(app)

    engagement = client.get("/api/engagement?days=7").json()
    [post] = [p for p in engagement["posts"] if p["history_id"] == history]
    assert post["likes"] == 5 and post["text"] == "Body for mastodon"
    assert engagement["totals"]["mastodon"]["likes"] == 5
    assert engagement["sources"][0]["platform"] == "mastodon"

    inbox = client.get("/api/inbox?unread=true").json()
    assert inbox["unread"] == 2 and len(inbox["items"]) == 2
    first = inbox["items"][0]["id"]
    marked = client.post("/api/inbox/read", json={"ids": [first]}).json()
    assert marked == {"changed": 1, "ids": [first], "unread": 1}
    assert client.post("/api/inbox/read", json={}).json()["unread"] == 0
    again = client.post("/api/inbox/read", json={"ids": [first], "unread": True})
    assert again.json()["unread"] == 1

    refresh = client.post("/api/engagement/refresh")
    assert refresh.status_code == 202 and refresh.json()["queued"] == ["mastodon"]


# --- failures stay contained (audit B10) ------------------------------------------
def test_one_bad_id_costs_only_its_own_numbers(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    good = _published("mastodon", "https://social.example/@me/111", "111")
    _published("mastodon", "https://social.example/@me/222", "222")
    transport, _ = _transport(
        {
            "/api/v1/statuses/111": httpx.Response(200, json=MASTODON_STATUS),
            "/api/v1/statuses/222": httpx.Response(500, json={"error": "boom"}),
            "/api/v1/notifications": httpx.Response(200, json=[]),
        }
    )

    result = asyncio.run(collect.sync("mastodon", transport_override=transport))

    assert _metrics(good)["likes"] == 5
    assert result["metrics"] == 1
    assert len(result["errors"]) == 1
    assert result["errors"][0].startswith("numbers: 1 of 2 post(s) unreadable (222)")
    assert result["inbox_new"] == 0


def test_sync_never_raises_and_still_records_the_read(monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")

    def broken(_platform, _days):
        raise RuntimeError("database gone")

    monkeypatch.setattr(store, "recent_posts", broken)

    result = asyncio.run(collect.sync("mastodon"))

    assert result["errors"] == ["read: RuntimeError: database gone"]
    assert store.last_sync("mastodon")["errors"] == result["errors"]


def test_threads_keep_fresh_never_raises(monkeypatch):
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "tok")
    threads.current()
    saved = threads._read_store()
    saved["since"] = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    saved["exchanged"] = True
    threads._write_store(saved)

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    async def refresh() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(unreachable)
        ) as client:
            await threads.keep_fresh(client)

    asyncio.run(refresh())  # logged, not raised

    assert threads._read_store()["access_token"] == "tok"
