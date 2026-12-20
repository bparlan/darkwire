"""Buffer transport: X, LinkedIn, Threads and Facebook Pages through Buffer's API.

Every request goes to an ``httpx.MockTransport``: nothing reaches Buffer.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from autonomedia import apis
from autonomedia.apis import buffer
from autonomedia.core import sessions
from autonomedia.core.config import registry
from autonomedia.core.database import init_db
from autonomedia.core.status import FAILED, NEEDS_AUTH, NEEDS_REVIEW, PUBLISHED

X_CHANNEL = {
    "id": "ch-x",
    "name": "darkwire",
    "displayName": "Darkwire",
    "service": "twitter",
    "isDisconnected": False,
    "isLocked": False,
    "externalLink": "https://x.com/darkwire",
}
LI_CHANNEL = {**X_CHANNEL, "id": "ch-li", "service": "linkedin", "name": "dw"}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    init_db()
    monkeypatch.setattr(apis, "EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setattr(buffer, "POLL_INTERVAL", 0)
    monkeypatch.setenv("BUFFER_API_KEY", "buf-key")
    monkeypatch.delenv("BUFFER_CHANNELS", raising=False)
    registry.save({"api_platforms": ["x", "linkedin"]})


def _buffer(
    channels: list[dict[str, Any]] | None = None,
    create: dict[str, Any] | None = None,
    reads: list[dict[str, Any]] | None = None,
    status: int = 200,
):
    """A transport answering Buffer's GraphQL operations; ``seen`` records bodies."""
    seen: list[dict[str, Any]] = []
    queue = list(reads or [])

    def route(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"auth": request.headers.get("Authorization"), **body})
        if status != 200:
            return httpx.Response(status, json={"errors": [{"message": "no"}]})
        query = body["query"]
        if "organizations" in query:
            data: dict[str, Any] = {"account": {"organizations": [{"id": "org-1"}]}}
        elif "channels(" in query:
            data = {
                "channels": channels
                if channels is not None
                else [X_CHANNEL, LI_CHANNEL]
            }
        elif "createPost" in query:
            data = {"createPost": create}
        else:
            post = queue.pop(0) if len(queue) > 1 else (queue[0] if queue else {})
            data = {"post": post}
        return httpx.Response(200, json={"data": data})

    return httpx.MockTransport(route), seen


def _publish(transport, platform: str = "x", text: str = "hello wire"):
    return asyncio.run(
        apis.publish(platform, text, "k-1", transport_override=transport)
    )


SENT = {
    "id": "p-1",
    "status": "sent",
    "text": "hello wire",
    "externalLink": "https://x.com/darkwire/status/1",
    "sentAt": "2026-12-18T10:00:00Z",
}


def test_publish_shares_now_on_the_platform_channel_and_reads_the_post_link():
    transport, seen = _buffer(
        create={
            "__typename": "PostActionSuccess",
            "post": {"id": "p-1", "status": "sending", "text": "hello wire"},
        },
        reads=[{"id": "p-1", "status": "sending"}, SENT, SENT],
    )
    result = _publish(transport)
    assert result["status"] == PUBLISHED
    assert result["url"] == "https://x.com/darkwire/status/1"
    assert result["observed_text"] == "hello wire"
    create = next(s for s in seen if "createPost" in s["query"])
    assert create["auth"] == "Bearer buf-key"
    assert create["variables"]["input"] == {
        "channelId": "ch-x",
        "text": "hello wire",
        "schedulingType": "automatic",
        "mode": "shareNow",
        "source": "darkwire",
    }


def test_linkedin_uses_its_own_channel():
    transport, seen = _buffer(
        create={"__typename": "PostActionSuccess", "post": {**SENT, "id": "p-2"}},
        reads=[{**SENT, "id": "p-2"}],
    )
    assert _publish(transport, "linkedin")["status"] == PUBLISHED
    create = next(s for s in seen if "createPost" in s["query"])
    assert create["variables"]["input"]["channelId"] == "ch-li"


@pytest.mark.parametrize(
    "kind", ["InvalidInputError", "LimitReachedError", "NotFoundError"]
)
def test_a_refused_post_failed_and_posted_nothing(kind):
    transport, _ = _buffer(create={"__typename": kind, "message": "too long"})
    result = _publish(transport)
    assert result["status"] == FAILED
    assert "too long" in result["error"]


def test_the_network_refusing_through_buffer_is_failed():
    transport, _ = _buffer(
        create={
            "__typename": "PostActionSuccess",
            "post": {"id": "p-3", "status": "sending"},
        },
        reads=[{"id": "p-3", "status": "error", "error": {"message": "duplicate"}}],
    )
    result = _publish(transport)
    assert result["status"] == FAILED
    assert "duplicate" in result["error"]


def test_still_sending_after_the_wait_needs_review(monkeypatch):
    monkeypatch.setattr(buffer, "POLL_TRIES", 2)
    transport, _ = _buffer(
        create={
            "__typename": "PostActionSuccess",
            "post": {"id": "p-4", "status": "sending"},
        },
        reads=[{"id": "p-4", "status": "sending"}],
    )
    result = _publish(transport)
    assert result["status"] == NEEDS_REVIEW
    assert "p-4" in result["error"]


def test_unexpected_buffer_error_needs_review():
    transport, _ = _buffer(create={"__typename": "UnexpectedError", "message": "boom"})
    assert _publish(transport)["status"] == NEEDS_REVIEW


def test_refused_key_needs_auth():
    transport, _ = _buffer(status=401)
    assert _publish(transport)["status"] == NEEDS_AUTH


def test_rate_limit_failed_and_nothing_sent():
    transport, _ = _buffer(status=429)
    assert _publish(transport)["status"] == FAILED


def test_missing_key_needs_auth(monkeypatch):
    monkeypatch.delenv("BUFFER_API_KEY")
    assert _publish(None)["status"] == NEEDS_AUTH


@pytest.mark.parametrize(
    "channels, expected",
    [
        ([], "no twitter channel"),
        ([{**X_CHANNEL, "isDisconnected": True}], "disconnected"),
        ([{**X_CHANNEL, "isLocked": True}], "locked"),
        ([X_CHANNEL, {**X_CHANNEL, "id": "ch-x2", "name": "other"}], "BUFFER_CHANNELS"),
    ],
)
def test_probe_explains_an_unusable_channel(channels, expected):
    transport, _ = _buffer(channels=channels)
    result = asyncio.run(apis.probe("x", transport_override=transport))
    assert result["live"] is False
    assert expected in result["reason"]


def test_buffer_channels_picks_one_of_two(monkeypatch):
    monkeypatch.setenv("BUFFER_CHANNELS", "x=ch-x2")
    transport, _ = _buffer(
        channels=[X_CHANNEL, {**X_CHANNEL, "id": "ch-x2", "name": "other"}]
    )
    result = asyncio.run(apis.probe("x", transport_override=transport))
    assert result["live"] is True
    assert result["handle"] == "@other"


def test_probe_records_the_handle_and_session_says_via_buffer():
    transport, _ = _buffer()
    result = asyncio.run(apis.probe("x", transport_override=transport))
    assert result["live"] is True and result["handle"] == "@darkwire"
    state = sessions.session_state("x")
    assert state["transport"] == apis.API
    assert state["via"] == "Buffer"


def test_x_stays_on_the_browser_when_not_switched():
    registry.save({"api_platforms": []})
    assert not apis.uses_api("x")
    assert sessions.session_state("x").get("transport", apis.BROWSER) == apis.BROWSER


# --- failures before sending (A6) ----------------------------------------------------
def _failing(on: str, inner: httpx.MockTransport) -> httpx.MockTransport:
    """``inner``, except that the first request whose query contains ``on`` is lost."""

    def route(request: httpx.Request) -> httpx.Response:
        if on in json.loads(request.content)["query"]:
            raise httpx.ReadTimeout("slow", request=request)
        return inner.handle_request(request)

    return httpx.MockTransport(route)


def test_a_lost_channel_lookup_failed_and_sent_nothing():
    inner, seen = _buffer(create={"__typename": "PostActionSuccess", "post": SENT})
    result = _publish(_failing("organizations", inner))
    assert result["status"] == FAILED
    assert "nothing was sent" in result["error"]
    assert not any("createPost" in s["query"] for s in seen)


def test_an_unexpected_channel_lookup_error_failed_and_sent_nothing():
    def route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "errors": [{"message": "boom", "extensions": {"code": "UNEXPECTED"}}]
            },
        )

    result = _publish(httpx.MockTransport(route))
    assert result["status"] == FAILED and "nothing was sent" in result["error"]


def test_a_lost_answer_to_the_post_itself_needs_review():
    inner, _ = _buffer(create={"__typename": "PostActionSuccess", "post": SENT})
    assert _publish(_failing("createPost", inner))["status"] == NEEDS_REVIEW


# --- the channel lookup is reused (C4) -----------------------------------------------
def test_the_channel_lookup_is_reused_until_it_expires(monkeypatch):
    transport, seen = _buffer(
        create={"__typename": "PostActionSuccess", "post": SENT}, reads=[SENT]
    )

    def lookups() -> int:
        return sum("organizations" in s["query"] for s in seen)

    assert _publish(transport)["status"] == PUBLISHED
    assert _publish(transport)["status"] == PUBLISHED
    assert lookups() == 1
    # A probe always asks Buffer afresh.
    asyncio.run(apis.probe("x", transport_override=transport))
    assert lookups() == 2
    # Another BUFFER_CHANNELS choice is another lookup.
    monkeypatch.setenv("BUFFER_CHANNELS", "x=ch-x")
    assert _publish(transport)["status"] == PUBLISHED
    assert lookups() == 3
    # And so is one past the cache's lifetime.
    monkeypatch.setattr(buffer, "CHANNEL_CACHE_SECONDS", 0)
    assert _publish(transport)["status"] == PUBLISHED
    assert lookups() == 4


# --- failures after sending (audit v2.0 A2, A5, B16) ----------------------------------
SENDING = {
    "__typename": "PostActionSuccess",
    "post": {"id": "p-5", "status": "sending"},
}


def _lost(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("gone", request=request)


@pytest.mark.parametrize(
    "status_read",
    [
        _lost,
        lambda request: httpx.Response(401, json={"errors": [{"message": "no"}]}),
        lambda request: httpx.Response(429, json={"errors": [{"message": "slow"}]}),
    ],
    ids=["connect-error", "401", "429"],
)
def test_a_failed_status_read_after_the_post_needs_review(status_read):
    """Buffer created the post: a failed poll is unclear, never 'nothing sent'."""
    inner, _ = _buffer(create=SENDING)

    def route(request: httpx.Request) -> httpx.Response:
        if "query Post(" in json.loads(request.content)["query"]:
            return status_read(request)
        return inner.handle_request(request)

    result = _publish(httpx.MockTransport(route))
    assert result["status"] == NEEDS_REVIEW
    assert "nothing was sent" not in result["error"]
    assert "after sending" in result["error"]


def test_errors_beside_a_created_post_are_not_a_refusal():
    """A5: a mutation result next to GraphQL errors means the post was made."""
    inner, _ = _buffer(reads=[SENT])

    def route(request: httpx.Request) -> httpx.Response:
        if "createPost" in json.loads(request.content)["query"]:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "createPost": {"__typename": "PostActionSuccess", "post": SENT}
                    },
                    "errors": [
                        {"message": "a field failed", "extensions": {"code": "X"}}
                    ],
                },
            )
        return inner.handle_request(request)

    assert _publish(httpx.MockTransport(route))["status"] == PUBLISHED


def test_a_refused_post_drops_the_cached_channel():
    """B16: the next post looks the channel up again after a refusal."""
    transport, seen = _buffer(create={"__typename": "NotFoundError", "message": "gone"})
    assert _publish(transport)["status"] == FAILED
    assert buffer._channel_cache == {}
    assert _publish(transport)["status"] == FAILED
    assert sum("organizations" in s["query"] for s in seen) == 2


# --- images (M34S2) ----------------------------------------------------------------
ORG_X = {**X_CHANNEL, "organizationId": "org-1"}


def _picture():
    import io

    from PIL import Image as PILImage

    out = io.BytesIO()
    PILImage.new("RGB", (400, 300), (7, 7, 7)).save(out, "JPEG")
    return apis.Image(out.getvalue(), "image/jpeg", 400, 300, "A grey photo.")


def _with_media(inner, upload: httpx.Response, assets: list[str] | None = None):
    """Blossom and Buffer's upload endpoint in front of the GraphQL fake."""
    seen: list[httpx.Request] = []
    statuses = list(assets or [])

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "blossom.primal.net":
            import hashlib

            digest = hashlib.sha256(request.content).hexdigest()
            return httpx.Response(
                201,
                json={
                    "url": f"https://blossom.primal.net/{digest}.jpg",
                    "sha256": digest,
                },
            )
        if request.url.host == "uploads.buffer.com":
            seen.append(request)
            return upload
        if b"assets(" in request.content:
            seen.append(request)
            status = statuses.pop(0) if statuses else "ready"
            return httpx.Response(
                200,
                json={
                    "data": {
                        "assets": {"edges": [{"node": {"id": "a1", "status": status}}]}
                    }
                },
            )
        return inner.handle_request(request)

    return httpx.MockTransport(route), seen


def _publish_image(transport) -> dict:
    return asyncio.run(
        apis.publish(
            "x", "hello wire", "k-1", image=_picture(), transport_override=transport
        )
    )


def test_an_image_is_copied_into_buffer_and_attached_to_the_post(monkeypatch):
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    monkeypatch.setattr(buffer, "ASSET_POLL_SECONDS", 0)
    inner, seen = _buffer(
        channels=[ORG_X],
        create={"__typename": "PostActionSuccess", "post": SENT},
        reads=[SENT],
    )
    transport, media = _with_media(
        inner,
        httpx.Response(202, json={"id": "a1", "status": "processing"}),
        assets=["processing", "ready"],
    )
    result = _publish_image(transport)
    assert result["status"] == PUBLISHED
    upload = media[0]
    assert str(upload.url) == buffer.UPLOADS
    assert upload.headers["Authorization"] == "Bearer buf-key"
    body = json.loads(upload.content)
    assert body["url"].startswith("https://blossom.primal.net/")
    assert body["metadata"] == {"name": "image.jpg", "organizationId": "org-1"}
    assert sum(b"assets(" in r.content for r in media) == 2  # polled until ready
    create = next(s for s in seen if "createPost" in s["query"])
    assert create["variables"]["input"]["assets"] == [{"image": {"id": "a1"}}]


def test_a_key_without_the_assets_scope_posts_nothing(monkeypatch):
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    inner, seen = _buffer(
        channels=[ORG_X], create={"__typename": "PostActionSuccess", "post": SENT}
    )
    transport, _ = _with_media(inner, httpx.Response(403, json={"error": "scope"}))
    result = _publish_image(transport)
    assert result["status"] == NEEDS_AUTH and "assets:write" in result["error"]
    assert not any("createPost" in s["query"] for s in seen)


def test_an_image_buffer_could_not_read_posts_nothing(monkeypatch):
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    monkeypatch.setattr(buffer, "ASSET_POLL_SECONDS", 0)
    inner, seen = _buffer(
        channels=[ORG_X], create={"__typename": "PostActionSuccess", "post": SENT}
    )
    transport, _ = _with_media(
        inner,
        httpx.Response(202, json={"id": "a1", "status": "processing"}),
        ["failed"],
    )
    result = _publish_image(transport)
    assert result["status"] == FAILED
    assert not any("createPost" in s["query"] for s in seen)
