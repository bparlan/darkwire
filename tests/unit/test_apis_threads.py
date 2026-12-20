"""Threads' official API: create a container, publish it, read the permalink.

Every request goes to an ``httpx.MockTransport``: nothing reaches Threads.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from autonomedia import apis
from autonomedia.apis import threads
from autonomedia.core import sessions
from autonomedia.core.config import registry
from autonomedia.core.database import init_db
from autonomedia.core.status import FAILED, NEEDS_AUTH, NEEDS_REVIEW, PUBLISHED

PERMALINK = "https://www.threads.com/@bparlan/post/abc"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    init_db()
    monkeypatch.setattr(apis, "EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setattr(threads, "store_path", lambda: tmp_path / "threads.json")
    monkeypatch.setattr(threads, "READY_INTERVAL", 0)
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "tok-1")
    monkeypatch.delenv("THREADS_APP_SECRET", raising=False)
    registry.save({"api_platforms": ["threads"]})


def _threads(
    status: str = "FINISHED",
    create: httpx.Response | None = None,
    publish: httpx.Response | None = None,
    me: httpx.Response | None = None,
    refresh: httpx.Response | None = None,
):
    """A transport answering the Threads endpoints; ``seen`` records requests."""
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith("/refresh_access_token") or path.endswith("/access_token"):
            return refresh or httpx.Response(200, json={"access_token": "tok-2"})
        if path.endswith("/me"):
            return me or httpx.Response(200, json={"id": "42", "username": "bparlan"})
        if path.endswith("/42/threads"):
            return create or httpx.Response(200, json={"id": "c-1"})
        if path.endswith("/42/threads_publish"):
            return publish or httpx.Response(200, json={"id": "m-1"})
        if path.endswith("/c-1"):
            return httpx.Response(200, json={"status": status, "id": "c-1"})
        if path.endswith("/m-1"):
            return httpx.Response(
                200,
                json={"id": "m-1", "permalink": PERMALINK, "text": "hello threads"},
            )
        return httpx.Response(404, json={"error": {"message": "unknown", "code": 100}})

    return httpx.MockTransport(route), seen


def _form(request: httpx.Request) -> dict[str, Any]:
    return dict(httpx.QueryParams(request.content.decode()))


def _publish(transport, text: str = "hello threads"):
    return asyncio.run(
        apis.publish("threads", text, "k-1", transport_override=transport)
    )


def test_publish_creates_a_text_container_then_publishes_it():
    transport, seen = _threads()
    result = _publish(transport)
    assert result["status"] == PUBLISHED
    assert result["url"] == PERMALINK
    assert result["observed_text"] == "hello threads"
    posts = [r for r in seen if r.method == "POST"]
    assert [r.url.path for r in posts] == [
        "/v1.0/42/threads",
        "/v1.0/42/threads_publish",
    ]
    assert _form(posts[0]) == {"media_type": "TEXT", "text": "hello threads"}
    assert _form(posts[1])["creation_id"] == "c-1"
    # The token travels in the header, never in a URL or a form body.
    graph = [r for r in seen if r.url.path.startswith("/v1.0/")]
    assert graph and all(r.headers["Authorization"] == "Bearer tok-1" for r in graph)
    assert not any("tok-1" in str(r.url) or b"tok-1" in r.content for r in graph)
    evidence = json.loads(Path(result["evidence_path"]).read_text())
    assert evidence["response"]["creation_id"] == "c-1"


def test_a_container_threads_refuses_is_never_published():
    transport, seen = _threads(status="ERROR")
    result = _publish(transport)
    assert result["status"] == FAILED
    assert not any(r.url.path.endswith("threads_publish") for r in seen)


def test_a_container_never_ready_is_failed_not_published(monkeypatch):
    monkeypatch.setattr(threads, "READY_TRIES", 2)
    transport, seen = _threads(status="IN_PROGRESS")
    assert _publish(transport)["status"] == FAILED
    assert not any(r.url.path.endswith("threads_publish") for r in seen)


def test_a_refused_create_failed():
    bad = httpx.Response(
        400,
        json={"error": {"message": "too many links", "code": 100, "type": "THREADS"}},
    )
    transport, _ = _threads(create=bad)
    result = _publish(transport)
    assert result["status"] == FAILED
    assert "too many links" in result["error"]


def test_expired_token_needs_auth():
    expired = httpx.Response(
        400, json={"error": {"message": "Session expired", "code": 190}}
    )
    transport, _ = _threads(me=expired)
    assert _publish(transport)["status"] == NEEDS_AUTH


def test_rate_limit_failed():
    limited = httpx.Response(400, json={"error": {"message": "limit", "code": 4}})
    transport, _ = _threads(create=limited)
    assert _publish(transport)["status"] == FAILED


def test_a_server_error_on_publish_needs_review():
    transport, _ = _threads(publish=httpx.Response(500, json={}))
    assert _publish(transport)["status"] == NEEDS_REVIEW


def test_missing_token_needs_auth(monkeypatch):
    monkeypatch.delenv("THREADS_ACCESS_TOKEN")
    assert _publish(None)["status"] == NEEDS_AUTH


def test_token_refreshed_after_a_week_and_kept(monkeypatch):
    transport, seen = _threads()
    threads.current()
    store = threads._read_store()
    old = threads._parse(store["since"]) - timedelta(days=8)
    store["since"] = old.isoformat()
    threads._write_store(store)
    assert _publish(transport)["status"] == PUBLISHED
    assert any(r.url.path.endswith("/refresh_access_token") for r in seen)
    assert threads._read_store()["access_token"] == "tok-2"
    # Later calls use the refreshed token, not the .env one.
    post = next(r for r in seen if r.url.path.endswith("/42/threads"))
    assert post.headers["Authorization"] == "Bearer tok-2"


def test_a_fresh_token_is_not_refreshed():
    transport, seen = _threads()
    assert _publish(transport)["status"] == PUBLISHED
    assert not any("access_token" in r.url.path for r in seen)


def test_a_new_env_token_replaces_the_stored_one(monkeypatch):
    threads.current()
    store = threads._read_store()
    store["access_token"] = "tok-old-refreshed"
    threads._write_store(store)
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "tok-new")
    assert threads.current()["access_token"] == "tok-new"


def test_app_secret_exchanges_a_short_token_once(monkeypatch):
    monkeypatch.setenv("THREADS_APP_SECRET", "sec")
    transport, seen = _threads()
    assert _publish(transport)["status"] == PUBLISHED
    exchanges = [r for r in seen if r.url.path == "/access_token"]
    assert len(exchanges) == 1
    assert exchanges[0].url.params["grant_type"] == "th_exchange_token"
    assert threads._read_store()["access_token"] == "tok-2"
    transport2, seen2 = _threads()
    _publish(transport2)
    assert not any(r.url.path == "/access_token" for r in seen2)


def test_probe_records_the_handle_and_session_is_api():
    transport, _ = _threads()
    result = asyncio.run(apis.probe("threads", transport_override=transport))
    assert result["live"] is True and result["handle"] == "@bparlan"
    state = sessions.session_state("threads")
    assert state["transport"] == apis.API and state["via"] == ""


def test_a_lost_answer_before_publishing_failed_and_sent_nothing():
    inner, seen = _threads()

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/42/threads"):
            seen.append(request)
            raise httpx.ReadTimeout("slow", request=request)
        return inner.handle_request(request)

    result = _publish(httpx.MockTransport(route))
    assert result["status"] == FAILED and "nothing was sent" in result["error"]
    assert not any(r.url.path.endswith("threads_publish") for r in seen)


def test_a_lost_answer_to_the_publish_call_needs_review():
    inner, _ = _threads()

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/threads_publish"):
            raise httpx.ReadTimeout("slow", request=request)
        return inner.handle_request(request)

    assert _publish(httpx.MockTransport(route))["status"] == NEEDS_REVIEW


def test_numbers_and_replies_keep_the_order_of_the_ids():
    def route(request: httpx.Request) -> httpx.Response:
        media_id, what = request.url.path.split("/")[-2:]
        if what == "insights":
            return httpx.Response(
                200,
                json={
                    "data": [{"name": "likes", "total_value": {"value": len(media_id)}}]
                },
            )
        return httpx.Response(200, json={"data": [{"id": f"r-{media_id}"}]})

    async def read():
        async with apis.http_client(httpx.MockTransport(route)) as client:
            ids = ["a", "bb", "ccc"]
            return (
                await threads.CLIENT.metrics(client, ids),
                await threads.CLIENT.inbox(client, ids),
            )

    numbers, replies = asyncio.run(read())
    assert list(numbers) == ["a", "bb", "ccc"] and numbers["ccc"]["likes"] == 3
    assert [r.external_id for r in replies] == ["r-a", "r-bb", "r-ccc"]
    assert [r.parent_id for r in replies] == ["a", "bb", "ccc"]


def test_the_token_store_is_private_from_the_start(tmp_path):
    import os
    import stat

    threads.current()
    path = threads.store_path()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert not path.with_suffix(".tmp").exists()


# --- audit v2.0: after-send reads, token exchange, renewal lock, inbox --------------
def test_a_crashing_read_after_publishing_still_reports_the_post(monkeypatch):
    """A2: the post is live; a failed permalink read never hides it."""
    transport, _ = _threads()
    real_get = threads._get

    async def get(client, path, params, what):
        if path == "m-1":
            raise RuntimeError("odd answer")
        return await real_get(client, path, params, what)

    monkeypatch.setattr(threads, "_get", get)
    result = _publish(transport)
    assert result["status"] == PUBLISHED
    assert result["url"] == "https://www.threads.com/@bparlan"


def test_a_failed_exchange_is_tried_again_later(monkeypatch):
    """B8: a wrong secret or a server error leaves the token unexchanged."""
    monkeypatch.setenv("THREADS_APP_SECRET", "sec")
    transport, seen = _threads(refresh=httpx.Response(500, json={"error": {}}))
    assert _publish(transport)["status"] == PUBLISHED
    store = threads._read_store()
    assert store["exchanged"] is False and store["access_token"] == "tok-1"
    # Not again within the retry interval...
    _publish(transport)
    assert sum(r.url.path == "/access_token" for r in seen) == 1
    # ...but after it, and a success ends the exchange.
    store["exchange_tried_at"] = (
        threads._now() - threads.EXCHANGE_RETRY_AFTER
    ).isoformat()
    threads._write_store(store)
    ok, _ = _threads()
    assert _publish(ok)["status"] == PUBLISHED
    store = threads._read_store()
    assert store["exchanged"] is True and store["access_token"] == "tok-2"


def test_a_refusal_saying_long_lived_ends_the_exchange(monkeypatch):
    monkeypatch.setenv("THREADS_APP_SECRET", "sec")
    refusal = httpx.Response(
        400, json={"error": {"message": "This is a long-lived token already"}}
    )
    transport, _ = _threads(refresh=refusal)
    assert _publish(transport)["status"] == PUBLISHED
    store = threads._read_store()
    assert store["exchanged"] is True and store["access_token"] == "tok-1"


def test_concurrent_callers_exchange_the_token_once(monkeypatch):
    """B9: the second caller waits and finds the exchanged token."""
    monkeypatch.setenv("THREADS_APP_SECRET", "sec")
    transport, seen = _threads()

    async def both() -> None:
        async with apis.http_client(transport) as client:
            await asyncio.gather(threads.keep_fresh(client), threads.keep_fresh(client))

    asyncio.run(both())
    assert sum(r.url.path == "/access_token" for r in seen) == 1
    assert threads._read_store()["access_token"] == "tok-2"


def _replies(failing: set[str], status: int = 500):
    def route(request: httpx.Request) -> httpx.Response:
        media_id = request.url.path.split("/")[-2]
        if media_id in failing:
            return httpx.Response(status, json={"error": {"message": "no", "code": 1}})
        return httpx.Response(200, json={"data": [{"id": f"r-{media_id}"}]})

    async def read(ids: list[str]):
        async with apis.http_client(httpx.MockTransport(route)) as client:
            return await threads.CLIENT.inbox(client, ids)

    return read


def test_one_unreadable_post_does_not_break_the_inbox():
    """B7: the failing post is skipped; the others are read."""
    replies = asyncio.run(_replies({"bb"})(["a", "bb", "ccc"]))
    assert [r.external_id for r in replies] == ["r-a", "r-ccc"]


def test_an_inbox_where_every_post_fails_or_the_token_is_refused_raises():
    with pytest.raises(apis.ApiError):
        asyncio.run(_replies({"a", "bb"})(["a", "bb"]))
    with pytest.raises(apis.AuthError):
        asyncio.run(_replies({"bb"}, status=401)(["a", "bb", "ccc"]))


# --- images (M34S2) ----------------------------------------------------------------
def _picture():
    import io

    from PIL import Image as PILImage

    out = io.BytesIO()
    PILImage.new("RGB", (400, 300), (7, 7, 7)).save(out, "JPEG")
    return apis.Image(out.getvalue(), "image/jpeg", 400, 300, "A grey photo.")


def _with_blossom(transport: httpx.MockTransport, status: int = 201):
    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "blossom.primal.net":
            if status != 201:
                return httpx.Response(status)
            import hashlib

            digest = hashlib.sha256(request.content).hexdigest()
            return httpx.Response(
                201,
                json={
                    "url": f"https://blossom.primal.net/{digest}.jpg",
                    "sha256": digest,
                },
            )
        return transport.handle_request(request)

    return httpx.MockTransport(route)


def test_an_image_thread_is_created_from_the_blossom_url_with_alt_text(monkeypatch):
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    inner, seen = _threads()
    result = asyncio.run(
        apis.publish(
            "threads",
            "hello threads",
            "k-1",
            image=_picture(),
            transport_override=_with_blossom(inner),
        )
    )
    assert result["status"] == PUBLISHED
    create = _form(next(r for r in seen if r.url.path == "/v1.0/42/threads"))
    assert create["media_type"] == "IMAGE"
    assert create["image_url"].startswith("https://blossom.primal.net/")
    assert create["alt_text"] == "A grey photo."
    assert create["text"] == "hello threads"


def test_a_failed_blossom_upload_creates_no_thread(monkeypatch):
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    inner, seen = _threads()
    result = asyncio.run(
        apis.publish(
            "threads",
            "hello",
            "k-1",
            image=_picture(),
            transport_override=_with_blossom(inner, status=503),
        )
    )
    assert result["status"] == FAILED and "nothing was sent" in result["error"]
    assert not any(r.method == "POST" for r in seen)
