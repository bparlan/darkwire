"""Contract tests for the FreeLLMAPI draft rewrite.

The rewrite is the one place a model touches stored text, so these tests pin
its observable contract without a network: the kill switch and the API key
both gate it, a gateway reply becomes the draft's text and identity, unusable
gateway answers raise ``RewriteError``, and ``ensure_draft`` formats and stores
exactly one draft per idea/platform, reusing it afterwards.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from autonomedia.ai import freellmapi
from autonomedia.ai.freellmapi import Rewrite, RewriteError
from autonomedia.content import drafts
from autonomedia.content.render import render_draft
from autonomedia.core.config import settings
from autonomedia.core.database import (
    close_connection,
    get_idea,
    get_pool,
    init_db,
    latest_content,
    store_idea,
)
from autonomedia.core.status import FAILED
from autonomedia.web.main import app
from autonomedia.web.routers.preview import PREVIEW_FAILED_DETAIL


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Point the database and the browser profiles at throwaway paths."""
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "drafts.db"))
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    init_db()
    try:
        yield get_pool()
    finally:
        close_connection()


@pytest.fixture
def client(db) -> TestClient:
    """HTTP client sharing the throwaway database from ``db``."""
    return TestClient(app)


@pytest.fixture
def gateway(monkeypatch):
    """A fake OpenAI-compatible gateway that records the one chat request."""
    state = SimpleNamespace(
        reply="  Draft from the model  ",
        model="resolved-model",
        error=None,
        request=None,
        options=None,
    )

    class _Completions:
        async def create(self, **kwargs):
            state.request = kwargs
            if state.error is not None:
                raise state.error
            message = SimpleNamespace(content=state.reply)
            return SimpleNamespace(
                model=state.model,
                choices=[SimpleNamespace(message=message)],
            )

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_Completions())

        def with_options(self, **options):
            state.options = options
            return self

        async def close(self) -> None:
            return None

    monkeypatch.setattr(freellmapi, "AsyncOpenAI", _FakeAsyncOpenAI)
    return state


def _turn_model_on(monkeypatch, *, model: str = "pinned-model") -> None:
    monkeypatch.setenv("AUTONOMEDIA_LLM", "on")
    monkeypatch.setenv("FREELLMAPI_API_KEY", "test-key")
    monkeypatch.setenv("FREELLMAPI_BASE_URL", "http://gateway.test/v1")
    monkeypatch.setenv("FREELLMAPI_MODEL", model)


def _stored_idea(topic: str = "Topic", content: str = "Base content") -> dict:
    return get_idea(store_idea(topic, content, ["mastodon"]))


def _draft_count(db, idea_id: str, platform: str = "mastodon") -> int:
    return db.execute(
        "SELECT COUNT(*) FROM contents WHERE idea_id = ? AND platform = ?",
        (idea_id, platform),
    ).fetchone()[0]


def _expected_body(content: str) -> str:
    return render_draft(
        "mastodon", content, profile_dir=str(settings.profile_dir("mastodon"))
    )


@pytest.mark.parametrize(
    ("switch", "api_key", "expected"),
    [
        ("off", "test-key", False),
        ("on", None, False),
        ("on", "test-key", True),
    ],
    ids=["switch-off", "missing-key", "configured"],
)
def test_enabled_requires_the_switch_and_an_api_key(
    monkeypatch, switch, api_key, expected
):
    monkeypatch.setenv("AUTONOMEDIA_LLM", switch)
    monkeypatch.setenv("FREELLMAPI_BASE_URL", "http://gateway.test/v1")
    monkeypatch.delenv("FREELLMAPI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    if api_key is not None:
        monkeypatch.setenv("FREELLMAPI_API_KEY", api_key)

    assert freellmapi.enabled() is expected


async def test_model_off_returns_the_idea_as_a_template_draft(monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_LLM", "off")

    result = await freellmapi.rewrite_for_platform(
        "mastodon", "Base content", topic="Topic"
    )

    assert result == Rewrite("Base content", "template", "v1")


async def test_gateway_reply_becomes_the_stripped_draft(monkeypatch, gateway):
    _turn_model_on(monkeypatch)

    result = await freellmapi.rewrite_for_platform(
        "mastodon", "Idea body", topic="Topic"
    )

    assert result == Rewrite("Draft from the model", "freellmapi", "resolved-model")
    assert gateway.request["model"] == "pinned-model"
    user_messages = [
        message for message in gateway.request["messages"] if message["role"] == "user"
    ]
    assert len(user_messages) == 1
    assert "Idea body" in user_messages[0]["content"]


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ("   \n\t ", None),
        (None, RuntimeError("gateway down")),
    ],
    ids=["blank-reply", "gateway-exception"],
)
async def test_unusable_gateway_answers_raise_rewrite_error(
    monkeypatch, gateway, reply, error
):
    _turn_model_on(monkeypatch)
    gateway.reply = reply
    gateway.error = error

    with pytest.raises(RewriteError) as excinfo:
        await freellmapi.rewrite_for_platform("mastodon", "Idea body")

    assert "mastodon" in str(excinfo.value)


async def test_first_draft_stores_the_model_body_and_identity(db, monkeypatch):
    replays = []

    async def fake_rewrite(platform, content, *, topic="", **envelope):
        replays.append((platform, content, topic))
        return Rewrite("model body", "freellmapi", "resolved-x")

    monkeypatch.setattr(drafts, "rewrite_for_platform", fake_rewrite)
    idea = _stored_idea()

    draft = await drafts.ensure_draft(idea, "mastodon")

    assert draft["body"] == _expected_body("model body")
    assert (draft["provider"], draft["model"]) == ("freellmapi", "resolved-x")
    assert latest_content(idea["id"], "mastodon")["id"] == draft["id"]
    assert replays == [("mastodon", "Base content", "Topic")]


async def test_a_stored_draft_is_reused_without_calling_the_model(db, monkeypatch):
    calls = 0

    async def fake_rewrite(platform, content, *, topic="", **envelope):
        nonlocal calls
        calls += 1
        return Rewrite("model body", "freellmapi", "resolved-x")

    monkeypatch.setattr(drafts, "rewrite_for_platform", fake_rewrite)
    idea = _stored_idea()

    first = await drafts.ensure_draft(idea, "mastodon")
    second = await drafts.ensure_draft(idea, "mastodon")

    assert calls == 1
    assert second["id"] == first["id"]
    assert second["body"] == first["body"]
    assert _draft_count(db, idea["id"]) == 1


async def test_model_off_stores_the_formatted_idea_as_a_template_draft(db, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_LLM", "off")
    idea = _stored_idea()

    draft = await drafts.ensure_draft(idea, "mastodon")

    assert draft["body"] == _expected_body("Base content")
    assert (draft["provider"], draft["model"]) == ("template", "v1")


async def test_preview_reports_a_rewrite_failure_and_stores_no_row(
    db, monkeypatch, client
):
    idea_id = store_idea("Topic", "Base content", ["mastodon"])

    async def boom(platform, content, *, topic="", **envelope):
        raise RewriteError("boom")

    monkeypatch.setattr(drafts, "rewrite_for_platform", boom)

    response = client.post(
        f"/api/ideas/{idea_id}/preview", json={"platforms": ["mastodon"]}
    )

    assert response.status_code == 200
    # The gateway's text stays in the log (audit v2.0 C3).
    assert response.json()["results"]["mastodon"] == {
        "status": FAILED,
        "error": PREVIEW_FAILED_DETAIL,
    }
    assert _draft_count(db, idea_id) == 0


async def test_preview_returns_the_rewrite_identity_and_stores_one_row(
    db, monkeypatch, client
):
    idea_id = store_idea("Topic", "Base content", ["mastodon"])

    async def fake_rewrite(platform, content, *, topic="", **envelope):
        return Rewrite("model body", "freellmapi", "resolved-x")

    monkeypatch.setattr(drafts, "rewrite_for_platform", fake_rewrite)

    response = client.post(
        f"/api/ideas/{idea_id}/preview", json={"platforms": ["mastodon"]}
    )

    assert response.status_code == 200
    result = response.json()["results"]["mastodon"]
    assert (result["provider"], result["model"]) == ("freellmapi", "resolved-x")
    assert result["rewrite"] == _expected_body("model body")
    stored = latest_content(idea_id, "mastodon")
    assert (stored["provider"], stored["model"], stored["body"]) == (
        "freellmapi",
        "resolved-x",
        result["rewrite"],
    )
    assert _draft_count(db, idea_id) == 1


async def test_rewrites_reuse_one_gateway_client(monkeypatch, gateway):
    """Audit C7: one client per loop, base URL and key, not one per call."""
    _turn_model_on(monkeypatch)
    built: list[object] = []
    fake = freellmapi.AsyncOpenAI

    class Counting(fake):  # type: ignore[misc, valid-type]
        def __init__(self, **kwargs):
            built.append(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(freellmapi, "AsyncOpenAI", Counting)
    gateway.reply = "First."
    await freellmapi.rewrite_for_platform("mastodon", "Idea body")
    gateway.reply = "Second."
    await freellmapi.rewrite_for_platform("mastodon", "Idea body")
    monkeypatch.setenv("FREELLMAPI_API_KEY", "other-key")
    await freellmapi.rewrite_for_platform("mastodon", "Idea body")

    assert [kwargs["api_key"] for kwargs in built] == ["test-key", "other-key"]


async def test_research_clustering_shares_the_gateway_client(monkeypatch, gateway):
    """Clustering goes through ``freellmapi.complete`` with its own options."""
    from autonomedia.research import cluster

    _turn_model_on(monkeypatch)
    built: list[object] = []
    fake = freellmapi.AsyncOpenAI

    class Counting(fake):  # type: ignore[misc, valid-type]
        def __init__(self, **kwargs):
            built.append(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(freellmapi, "AsyncOpenAI", Counting)
    await freellmapi.rewrite_for_platform("mastodon", "Idea body")
    gateway.reply = "  [] "
    text = await cluster.ask_model([{"id": 1, "title": "t", "source": "s"}])

    assert text == "[]"
    assert len(built) == 1
    assert gateway.options == {
        "timeout": cluster.CLUSTER_TIMEOUT_SECONDS,
        "max_retries": cluster.CLUSTER_MAX_RETRIES,
    }
    assert gateway.request["max_tokens"] == cluster.CLUSTER_MAX_TOKENS


# --- fitting the platform's limit --------------------------------------------------
def _replies(gateway, monkeypatch, texts: list[str]) -> list[list[dict]]:
    """Answer each call with the next text; returns the messages of each call."""
    calls: list[list[dict]] = []

    async def complete(_client, *, messages, **_):
        calls.append(list(messages))
        return texts[min(len(calls), len(texts)) - 1], "m"

    monkeypatch.setattr(freellmapi, "_complete", complete)
    return calls


async def test_the_model_is_told_the_room_the_link_and_tags_leave(db, gateway):
    link = "https://example.org/" + "a" * 60
    prompt = freellmapi._prompt(
        "farcaster", "T", "notes", hashtags=["#one", "#two"], link=link
    )
    room = 320 - len(f"#one #two {link}") - 4
    assert f"Hard limit: {room} characters" in prompt
    assert f"about {room // 7} words" in prompt


async def test_a_long_reply_is_shortened_twice_before_the_template(
    db, gateway, monkeypatch
):
    _turn_model_on(monkeypatch)
    calls = _replies(gateway, monkeypatch, ["w" * 400, "w" * 340, "fits"])

    rewrite = await freellmapi.rewrite_for_platform("farcaster", "notes")

    assert rewrite.text == "fits" and rewrite.provider == freellmapi.GATEWAY_PROVIDER
    assert "at most 272 characters" in calls[1][-1]["content"]
    assert "at most 208 characters" in calls[2][-1]["content"]

    _replies(gateway, monkeypatch, ["w" * 400])
    rewrite = await freellmapi.rewrite_for_platform("farcaster", "notes")
    assert rewrite.provider == freellmapi.TEMPLATE_PROVIDER


async def test_farcaster_counts_bytes_not_characters(db, gateway, monkeypatch):
    from autonomedia.content.checks import check_variant

    _turn_model_on(monkeypatch)
    turkish = "ş" * 200  # 200 characters, 400 bytes
    calls = _replies(gateway, monkeypatch, [turkish, "kısa"])

    rewrite = await freellmapi.rewrite_for_platform("farcaster", "notes")

    assert rewrite.text == "kısa" and len(calls) == 2
    limit = {c.name: c for c in check_variant(turkish, platform="farcaster", link=None)}
    assert not limit["limit"].ok and limit["limit"].detail == "400/320 bytes"


async def test_a_reply_that_is_the_models_reasoning_is_asked_for_again(
    db, gateway, monkeypatch
):
    _turn_model_on(monkeypatch)
    thinking = "We need to produce a post body only, following constraints"
    leaked = SimpleNamespace(
        finish_reason="stop",
        message=SimpleNamespace(content=thinking, reasoning=thinking),
    )
    cut_off = SimpleNamespace(
        finish_reason="length", message=SimpleNamespace(content="Half a po")
    )
    good = SimpleNamespace(
        finish_reason="stop",
        message=SimpleNamespace(content="The post", reasoning="Short, then."),
    )
    replies = [leaked, cut_off, good]

    async def create(**_):
        return SimpleNamespace(model="m", choices=[replies.pop(0)])

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    monkeypatch.setattr(freellmapi, "_client", lambda: client)

    # LinkedIn's limit is long enough to have stored the reasoning as a draft.
    assert (await freellmapi.rewrite_for_platform("linkedin", "notes")).text == (
        "The post"
    )

    replies[:] = [leaked] * 3
    with pytest.raises(RewriteError, match="the model's reasoning"):
        await freellmapi.rewrite_for_platform("linkedin", "notes")


# --- tagging only accounts the idea names ------------------------------------------
def _own_brand() -> None:
    from autonomedia.core.database import create_brand, set_brand_handle

    create_brand("me", "Me")
    set_brand_handle("me", "x", "@my_handle")


async def test_a_reply_tagging_an_account_the_idea_does_not_name_is_corrected(
    db, gateway, monkeypatch
):
    _turn_model_on(monkeypatch)
    _own_brand()
    calls = _replies(gateway, monkeypatch, ["My page. @my_handle", "My page."])

    draft = await drafts.rerender_draft(get_idea(_stored_idea()["id"]), "x")

    assert draft["body"].startswith("My page.") and "@" not in draft["body"]
    assert len(calls) == 2 and "tags @my_handle" in calls[1][-1]["content"]


async def test_a_reply_that_keeps_tagging_is_refused_and_nothing_is_stored(
    db, gateway, monkeypatch
):
    _turn_model_on(monkeypatch)
    _own_brand()
    row = get_idea(_stored_idea()["id"])
    calls = _replies(gateway, monkeypatch, ["My page. @my_handle"])

    with pytest.raises(RewriteError, match="tags @my_handle, which the idea does not"):
        await drafts.rerender_draft(row, "x")

    assert len(calls) == 1 + freellmapi.UNTAG_TRIES
    assert _draft_count(db, row["id"], "x") == 0


async def test_earlier_posts_are_shown_without_their_links():
    prompt = freellmapi._prompt(
        "x", "T", "notes", avoid=["Old words https://linktr.ee/me", "https://a.b/c"]
    )
    assert "---\nOld words\n---\n" in prompt and "linktr.ee" not in prompt
