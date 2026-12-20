"""M29S3: history readers for Threads, Farcaster, Nostr and Lens.

Requests go to an ``httpx.MockTransport`` and relays to a fake ``query``:
nothing reaches a platform.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from autonomedia.apis import OwnPost, farcaster, lens, nostr, threads

NOW = datetime.now(UTC)
SINCE = NOW - timedelta(days=90)


def _iso(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def _read(client_api: Any, handler) -> list[OwnPost]:
    async def run() -> list[OwnPost]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await client_api.history(client, SINCE)

    return asyncio.run(run())


def test_threads_history_pages_and_skips_reposts(monkeypatch):
    async def fresh(client):
        return None

    monkeypatch.setattr(threads, "keep_fresh", fresh)
    monkeypatch.setattr(threads, "_token", lambda: "tok")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/me/threads")
        assert int(request.url.params["since"]) == int(SINCE.timestamp())
        if "after" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "1",
                            "permalink": "https://threads.net/@me/post/1",
                            "text": "hi @acme #news https://x.example",
                            "timestamp": _iso(1).replace("+00:00", "+0000"),
                            "media_type": "TEXT_POST",
                        },
                        {
                            "id": "2",
                            "timestamp": _iso(2),
                            "media_type": "REPOST_FACADE",
                        },
                    ],
                    "paging": {"cursors": {"after": "A"}, "next": "https://next"},
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [{"id": "3", "text": "later", "timestamp": _iso(10)}],
                "paging": {"cursors": {"after": "B"}},
            },
        )

    found = _read(threads.CLIENT, handler)

    assert [p.external_id for p in found] == ["1", "3"]
    assert found[0].mentions == ["@acme"]
    assert found[0].tags == ["news"]
    assert found[0].has_link is True
    assert found[0].likes is None  # Threads numbers cost a request per post


def test_farcaster_history_reads_casts_with_numbers(monkeypatch):
    async def account(self, client, *, fresh=False):
        return {"fid": 5, "username": "me"}

    monkeypatch.setattr(farcaster.FarcasterClient, "account", account)

    def cast(h: str, days: float, **extra: Any) -> dict[str, Any]:
        return {
            "hash": h,
            "author": {"fid": 5},
            "text": f"cast {h}",
            "timestamp": _iso(days).replace("+00:00", "Z"),
            "reactions": {"likes_count": 3, "recasts_count": 1},
            "replies": {"count": 2},
            **extra,
        }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/feed/user/casts")
        assert request.url.params["fid"] == "5"
        assert request.url.params["include_replies"] == "false"
        if "cursor" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "casts": [
                        cast("0xa", 1, mentioned_profiles=[{"username": "acme"}]),
                        cast("0xb", 5, embeds=[{"url": "https://x.example"}]),
                    ],
                    "next": {"cursor": "c2"},
                },
            )
        return httpx.Response(200, json={"casts": [cast("0xc", 100)], "next": {}})

    found = _read(farcaster.CLIENT, handler)

    assert [p.external_id for p in found] == ["0xa", "0xb"]
    assert (found[0].likes, found[0].reposts, found[0].replies) == (3, 1, 2)
    assert found[0].mentions == ["@acme"]
    assert found[1].has_link is True
    assert found[0].url.startswith(f"{farcaster.WEB}/me/0xa")


def test_nostr_history_skips_replies_and_counts_reactions(monkeypatch):
    mine = "a" * 64
    monkeypatch.setattr(nostr, "own_pubkey", lambda: mine)
    asked: list[dict[str, Any]] = []
    note = {
        "id": "1" * 64,
        "pubkey": mine,
        "kind": 1,
        "created_at": int(NOW.timestamp()) - 3600,
        "content": "hello #nostr",
        "tags": [["t", "nostr"]],
    }
    reply = {**note, "id": "2" * 64, "tags": [["e", "f" * 64]]}
    like = {
        "id": "3" * 64,
        "pubkey": "b" * 64,
        "kind": 7,
        "content": "+",
        "tags": [["e", note["id"]]],
    }

    async def fake_query(filters):
        asked.append(filters[0])
        if filters[0].get("authors"):
            return [note, reply], 1
        return [like], 1

    monkeypatch.setattr(nostr, "query", fake_query)

    found = _read(nostr.CLIENT, lambda request: httpx.Response(404))

    assert asked[0]["since"] == int(SINCE.timestamp())
    assert [p.external_id for p in found] == [note["id"]]
    assert found[0].likes == 1
    assert found[0].tags == ["nostr"]
    assert found[0].url.startswith(nostr.WEB)


def test_lens_history_filters_by_the_signed_in_account(monkeypatch):
    async def token(client):
        return "tok"

    monkeypatch.setattr(lens, "access_token", token)

    def post(pid: str, days: float, *, comment: bool = False) -> dict[str, Any]:
        return {
            "__typename": "Post",
            "id": pid,
            "slug": pid,
            "timestamp": _iso(days).replace("+00:00", "Z"),
            "commentOn": {"id": "x"} if comment else None,
            "metadata": {"content": f"post {pid} @friend"},
            "stats": {"comments": 1, "reposts": 2, "quotes": 0, "upvotes": 7},
        }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "query Me" in body["query"]:
            return httpx.Response(
                200,
                json={"data": {"me": {"loggedInAs": {"account": {"address": "0xA"}}}}},
            )
        request_vars = body["variables"]["request"]
        assert request_vars["filter"] == {"authors": ["0xA"]}
        if "cursor" not in request_vars:
            items = [post("p1", 1), post("p2", 2, comment=True)]
            return httpx.Response(
                200,
                json={"data": {"posts": {"items": items, "pageInfo": {"next": "n"}}}},
            )
        items = [post("p3", 120)]
        return httpx.Response(
            200, json={"data": {"posts": {"items": items, "pageInfo": {"next": None}}}}
        )

    found = _read(lens.CLIENT, handler)

    assert [p.external_id for p in found] == ["p1"]
    assert (found[0].likes, found[0].reposts, found[0].replies) == (7, 2, 1)
    assert found[0].mentions == ["@friend"]
