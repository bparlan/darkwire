"""Official-API transports for Mastodon and Bluesky.

Every request goes to an ``httpx.MockTransport``: nothing reaches a platform.
The outcome rules match the browser path: a refusal is ``failed`` (nothing
posted), a refused credential is ``needs_auth``, and anything that may have
posted without a clear answer is ``needs_review``.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from autonomedia import apis
from autonomedia.apis import bluesky, mastodon
from autonomedia.core import sessions
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    get_post_history,
    init_db,
    save_content,
    store_idea,
)
from autonomedia.core.status import (
    FAILED,
    GREEN,
    NEEDS_AUTH,
    NEEDS_REVIEW,
    PUBLISHED,
    UNINITIALIZED,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    init_db()
    monkeypatch.setattr(apis, "EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setenv("MASTODON_URL", "https://social.example")
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "tok")
    monkeypatch.setenv("BLUESKY_HANDLE", "me.bsky.social")
    monkeypatch.setenv("BLUESKY_APP_PASSWORD", "app-pass")
    bluesky._session.clear()
    registry.save({"api_platforms": ["mastodon", "bluesky"]})


def _mastodon(handler):
    """A transport answering Mastodon's three endpoints through ``handler``."""
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(route), seen


def _ok_mastodon(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v1/statuses" and request.method == "POST":
        return httpx.Response(
            200,
            json={
                "id": "111",
                "url": "https://social.example/@me/111",
                "content": "<p>Hello world</p>",
            },
        )
    if request.url.path == "/api/v1/statuses/111":
        return httpx.Response(200, json={"content": "<p>Hello world</p>"})
    if request.url.path == "/api/v1/accounts/verify_credentials":
        return httpx.Response(200, json={"acct": "me"})
    return httpx.Response(404)


def _publish(platform: str, transport, text: str = "Hello world") -> dict:
    return asyncio.run(
        apis.publish(platform, text, "key-1", transport_override=transport)
    )


# --- Mastodon ----------------------------------------------------------------------
def test_mastodon_posts_once_with_an_idempotency_key_and_reads_it_back():
    transport, seen = _mastodon(_ok_mastodon)
    result = _publish("mastodon", transport)

    assert result["status"] == PUBLISHED
    assert result["url"] == "https://social.example/@me/111"
    assert result["observed_text"] == "Hello world"
    post = seen[0]
    assert post.headers["Authorization"] == "Bearer tok"
    assert post.headers["Idempotency-Key"] == "key-1"
    assert json.loads(post.content) == {"status": "Hello world", "visibility": "public"}
    evidence = json.loads(Path(result["evidence_path"]).read_text())
    assert evidence["read_back"] is True and "tok" not in json.dumps(evidence)


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("This is what I learned in the workshop", "en"),
        ("Bugün atölyede çok şey öğrendim", "tr"),
        ("Hello world", None),  # unclear: the platform's own default stays
        ("Yayında https://ex.com/how-to-be-the-a #the @you", "tr"),
    ],
)
def test_mastodon_and_bluesky_are_told_the_language(text, language):
    """0.57.2: filters and translation go by it."""
    transport, seen = _mastodon(_ok_mastodon)
    _publish("mastodon", transport, text)
    assert json.loads(seen[0].content).get("language") == language

    calls: list[httpx.Request] = []
    _publish("bluesky", _bluesky_transport(calls), text)
    create = next(c for c in calls if c.url.path.endswith("createRecord"))
    langs = json.loads(create.content)["record"].get("langs")
    assert langs == ([language] if language else None)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (httpx.Response(401, json={"error": "invalid token"}), NEEDS_AUTH),
        (httpx.Response(422, json={"error": "Text too long"}), FAILED),
        (httpx.Response(429, json={"error": "Too many"}), FAILED),
        (httpx.Response(502), NEEDS_REVIEW),
    ],
)
def test_mastodon_answers_map_to_outcomes(answer, expected):
    transport, _ = _mastodon(lambda request: answer)
    assert _publish("mastodon", transport)["status"] == expected


def test_a_lost_answer_after_sending_needs_review_but_a_refused_connect_fails():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request):
        raise httpx.ConnectError("no route", request=request)

    assert _publish("mastodon", httpx.MockTransport(timeout))["status"] == NEEDS_REVIEW
    failed = _publish("mastodon", httpx.MockTransport(refused))
    assert failed["status"] == FAILED and "nothing was sent" in failed["error"]


def test_missing_credentials_need_auth_without_any_request(monkeypatch):
    monkeypatch.delenv("MASTODON_ACCESS_TOKEN")
    transport, seen = _mastodon(_ok_mastodon)
    result = _publish("mastodon", transport)
    assert result["status"] == NEEDS_AUTH and "MASTODON_ACCESS_TOKEN" in result["error"]
    assert seen == []


# --- Bluesky -----------------------------------------------------------------------
def test_facets_use_utf8_byte_offsets_for_links_and_tags():
    text = "Çok iyi 🎉 #Music at https://ex.com/a#frag."
    found = bluesky.link_and_tag_facets(text)
    by_type = {f["features"][0]["$type"].rsplit("#", 1)[1]: f for f in found}
    raw = text.encode()
    link = by_type["link"]["index"]
    assert raw[link["byteStart"] : link["byteEnd"]] == b"https://ex.com/a#frag"
    tag = by_type["tag"]["index"]
    assert raw[tag["byteStart"] : tag["byteEnd"]] == b"#Music"
    assert len(found) == 2  # the #frag inside the link is not a tag


def _bluesky_transport(calls: list[httpx.Request], *, login_status: int = 200):
    def route(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path.endswith("createSession"):
            if login_status != 200:
                return httpx.Response(login_status, json={"error": "AuthFactor"})
            return httpx.Response(
                200,
                json={
                    "did": "did:plc:me",
                    "handle": "me.bsky.social",
                    "accessJwt": "jwt",
                },
            )
        if path.endswith("resolveHandle"):
            if request.url.params["handle"] == "audius.bsky.social":
                return httpx.Response(200, json={"did": "did:plc:audius"})
            return httpx.Response(400, json={"error": "unknown"})
        if path.endswith("createRecord"):
            return httpx.Response(
                200, json={"uri": "at://did:plc:me/app.bsky.feed.post/3abc", "cid": "c"}
            )
        if path.endswith("getRecord"):
            return httpx.Response(200, json={"value": {"text": "stored text"}})
        return httpx.Response(404)

    return httpx.MockTransport(route)


def test_bluesky_posts_a_record_with_facets_and_builds_the_post_link():
    calls: list[httpx.Request] = []
    text = "Hi @audius.bsky.social and @ghost.example.com #Music https://ex.com"
    result = _publish("bluesky", _bluesky_transport(calls), text)

    assert result["status"] == PUBLISHED
    assert result["url"] == "https://bsky.app/profile/me.bsky.social/post/3abc"
    assert result["observed_text"] == "stored text"
    create = next(c for c in calls if c.url.path.endswith("createRecord"))
    assert create.headers["Authorization"] == "Bearer jwt"
    body = json.loads(create.content)
    assert body["repo"] == "did:plc:me" and body["record"]["text"] == text
    assert body["record"]["langs"] == ["en"]
    kinds = [
        f["features"][0]["$type"].rsplit("#", 1)[1] for f in body["record"]["facets"]
    ]
    assert kinds == ["mention", "tag", "link"]  # the unknown handle stays plain


def test_bluesky_reuses_its_session_and_a_refused_password_needs_auth():
    calls: list[httpx.Request] = []
    transport = _bluesky_transport(calls)
    _publish("bluesky", transport, "one")
    _publish("bluesky", transport, "two")
    assert sum(c.url.path.endswith("createSession") for c in calls) == 1

    bluesky._session.clear()
    refused = _publish("bluesky", _bluesky_transport([], login_status=400), "x")
    assert refused["status"] == NEEDS_AUTH


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, content=b"<html>not json</html>"),
        httpx.Response(200, json=["not", "an", "object"]),
    ],
    ids=["not-json", "a-list"],
)
def test_an_unreadable_mention_lookup_failed_and_sent_nothing(answer):
    """Audit v2.0 B17: a bad answer before the post is FAILED, not a halt."""
    calls: list[httpx.Request] = []
    inner = _bluesky_transport(calls)

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("resolveHandle"):
            return answer
        return inner.handle_request(request)

    result = _publish("bluesky", httpx.MockTransport(route), "Hi @someone.bsky.social")
    assert result["status"] == FAILED and "nothing was sent" in result["error"]
    assert not any(c.url.path.endswith("createRecord") for c in calls)


# --- session truth -------------------------------------------------------------
def test_an_api_platform_session_comes_from_its_credentials_and_api_check(monkeypatch):
    monkeypatch.delenv("BLUESKY_APP_PASSWORD")
    state = sessions.session_state("bluesky")
    assert (
        state["status"] == UNINITIALIZED and "BLUESKY_APP_PASSWORD" in state["reason"]
    )
    assert state["transport"] == "api"

    transport, _ = _mastodon(_ok_mastodon)
    assert sessions.session_state("mastodon")["status"] == "stale"  # not checked yet
    result = asyncio.run(apis.probe("mastodon", transport_override=transport))
    sessions.record_probes([result])
    state = sessions.session_state("mastodon")
    assert state["status"] == GREEN and state["handle"] == "@me@social.example"


def test_a_platform_off_the_api_list_keeps_its_browser_session():
    registry.save({"api_platforms": []})
    assert sessions.session_state("mastodon").get("transport") is None


# --- the publish path ---------------------------------------------------------------
def test_run_publish_goes_through_the_api_and_records_the_proof(monkeypatch):
    from autonomedia.publish import run as publish_module

    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    idea_id = store_idea("topic", "Base.", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Hello world")["id"]
    approve_content(content_id)
    transport, _ = _mastodon(_ok_mastodon)
    sessions.record_probes(
        [asyncio.run(apis.probe("mastodon", transport_override=transport))]
    )

    sent: list[tuple[str, str, str]] = []
    real_publish = apis.publish

    async def fake_publish(platform, text, key, **_):
        sent.append((platform, text, key))
        return await real_publish(platform, text, key, transport_override=transport)

    monkeypatch.setattr(publish_module.apis, "publish", fake_publish)
    result = asyncio.run(publish_module.run_publish(content_id))

    assert result["outcome"] == PUBLISHED, result
    # Audit A4: one key per draft, so a retry is deduplicated by the API.
    assert sent and sent[0][2] == f"darkwire-{content_id}"
    [row] = [h for h in get_post_history(idea_id) if h["content_id"] == content_id]
    assert row["published_url"] == "https://social.example/@me/111"
    from autonomedia.core.database import get_pool

    stored = (
        get_pool()
        .execute("SELECT external_id FROM post_history WHERE id = ?", (row["id"],))
        .fetchone()
    )
    assert stored[0] == "111"  # the id engagement reads use


# --- failures before sending (A6) ----------------------------------------------------
def test_a_lost_answer_on_the_bluesky_handle_lookup_failed_and_sent_nothing():
    calls: list[httpx.Request] = []
    inner = _bluesky_transport(calls)

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("resolveHandle"):
            raise httpx.ReadTimeout("slow", request=request)
        return inner.handle_request(request)

    result = _publish("bluesky", httpx.MockTransport(route), "Hi @audius.bsky.social")
    assert result["status"] == FAILED
    assert "nothing was sent" in result["error"]
    assert not any(c.url.path.endswith("createRecord") for c in calls)


def test_a_lost_answer_on_the_bluesky_post_itself_needs_review():
    calls: list[httpx.Request] = []
    inner = _bluesky_transport(calls)

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("createRecord"):
            raise httpx.ReadTimeout("slow", request=request)
        return inner.handle_request(request)

    result = _publish("bluesky", httpx.MockTransport(route), "Hi there")
    assert result["status"] == NEEDS_REVIEW


def test_a_server_error_on_the_bluesky_sign_in_failed_and_sent_nothing():
    calls: list[httpx.Request] = []
    result = _publish("bluesky", _bluesky_transport(calls, login_status=502))
    assert result["status"] == FAILED and "nothing was sent" in result["error"]
    assert not any(c.url.path.endswith("createRecord") for c in calls)


# --- concurrent reads (C4) -----------------------------------------------------------
def test_mastodon_numbers_are_read_concurrently_within_the_limit(monkeypatch):
    from autonomedia.apis import _http

    monkeypatch.setattr(_http, "READ_CONCURRENCY", 2)
    in_flight = {"now": 0, "most": 0}

    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            in_flight["now"] += 1
            in_flight["most"] = max(in_flight["most"], in_flight["now"])
            await asyncio.sleep(0.01)
            in_flight["now"] -= 1
            status_id = request.url.path.rsplit("/", 1)[-1]
            if status_id == "gone":
                return httpx.Response(404)
            return httpx.Response(200, json={"favourites_count": int(status_id)})

    async def read():
        async with apis.http_client(Slow()) as client:
            return await mastodon.CLIENT.metrics(client, ["1", "2", "gone", "3", "4"])

    found = asyncio.run(read())
    assert list(found) == ["1", "2", "3", "4"]  # order kept, the deleted one left out
    assert found["3"]["likes"] == 3
    assert in_flight["most"] == 2


# --- images (M33) ------------------------------------------------------------------
def _image(size=(3000, 2000), alt="A green field.") -> apis.Image:
    import io

    from PIL import Image as PILImage

    out = io.BytesIO()
    PILImage.effect_noise(size, 60).convert("RGB").save(out, "JPEG", quality=95)
    return apis.Image(out.getvalue(), "image/jpeg", size[0], size[1], alt)


def _publish_image(platform: str, transport, image: apis.Image) -> dict:
    return asyncio.run(
        apis.publish(
            platform,
            "With a picture",
            "key-1",
            image=image,
            transport_override=transport,
        )
    )


def test_mastodon_uploads_the_fitted_image_with_alt_then_posts_with_it(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/instance":
            return httpx.Response(
                200,
                json={
                    "configuration": {
                        "media_attachments": {
                            "image_size_limit": 200_000,
                            "image_matrix_limit": 1_000_000,
                        }
                    }
                },
            )
        if request.url.path == "/api/v2/media":
            return httpx.Response(202, json={"id": "m1", "url": None})
        if request.url.path == "/api/v1/media/m1":
            return httpx.Response(200, json={"id": "m1", "url": "https://x/m1.jpg"})
        return _ok_mastodon(request)

    transport, seen = _mastodon(handler)
    monkeypatch.setattr(mastodon, "MEDIA_WAIT_SECONDS", 0)
    result = _publish_image("mastodon", transport, _image())
    assert result["status"] == PUBLISHED
    upload = next(r for r in seen if r.url.path == "/api/v2/media")
    assert "Idempotency-Key" not in upload.headers
    body = upload.content
    assert b'name="description"' in body and b"A green field." in body
    assert len(body) < 200_000 + 2_000  # fitted to the instance's byte limit
    post = next(
        r for r in seen if r.url.path == "/api/v1/statuses" and r.method == "POST"
    )
    assert json.loads(post.content)["media_ids"] == ["m1"]
    assert post.headers["Idempotency-Key"] == "key-1"


def test_a_failed_mastodon_upload_posts_nothing():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/media":
            return httpx.Response(503)
        return _ok_mastodon(request)

    transport, seen = _mastodon(handler)
    result = _publish_image("mastodon", transport, _image((400, 300)))
    assert result["status"] == FAILED and "nothing was sent" in result["error"]
    assert not any(r.url.path == "/api/v1/statuses" for r in seen)


def test_bluesky_uploads_a_blob_and_embeds_it_with_alt_and_aspect_ratio():
    calls: list[httpx.Request] = []
    inner = _bluesky_transport(calls)

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("uploadBlob"):
            calls.append(request)
            return httpx.Response(
                200,
                json={
                    "blob": {
                        "$type": "blob",
                        "ref": {"$link": "b1"},
                        "mimeType": "image/jpeg",
                        "size": 9,
                    }
                },
            )
        return inner.handle_request(request)

    result = _publish_image("bluesky", httpx.MockTransport(route), _image())
    assert result["status"] == PUBLISHED
    upload = next(c for c in calls if c.url.path.endswith("uploadBlob"))
    assert upload.headers["Content-Type"] == "image/jpeg"
    assert upload.headers["Authorization"] == "Bearer jwt"
    assert len(upload.content) <= 1_000_000
    record = json.loads(
        next(c for c in calls if c.url.path.endswith("createRecord")).content
    )["record"]
    embed = record["embed"]
    assert embed["$type"] == "app.bsky.embed.images"
    image = embed["images"][0]
    assert image["alt"] == "A green field."
    assert image["image"]["ref"] == {"$link": "b1"}
    assert max(image["aspectRatio"].values()) <= 2000


def test_a_refused_bluesky_upload_posts_nothing():
    calls: list[httpx.Request] = []
    inner = _bluesky_transport(calls)

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("uploadBlob"):
            return httpx.Response(400, json={"error": "BlobTooLarge"})
        return inner.handle_request(request)

    result = _publish_image("bluesky", httpx.MockTransport(route), _image((400, 300)))
    assert result["status"] == FAILED
    assert not any(c.url.path.endswith("createRecord") for c in calls)


def test_an_image_on_a_platform_without_an_upload_route_sends_nothing(monkeypatch):
    class TextOnly:
        def missing(self):
            return None

    monkeypatch.setattr(apis, "clients", lambda: {"threads": TextOnly()})
    result = asyncio.run(
        apis.publish(
            "threads",
            "x",
            "k",
            image=_image((400, 300)),
            transport_override=httpx.MockTransport(lambda r: httpx.Response(500)),
        )
    )
    assert result["status"] == FAILED
    assert "images are not supported on threads" in result["error"]
