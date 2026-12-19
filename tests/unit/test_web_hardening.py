"""Audit A7, A14, A15, A18: input bounds, probes as POSTs, quiet errors, opt-ins.

No browser and no network: probes are faked, the server is never started.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia.ai.freellmapi import RewriteError
from autonomedia.content import drafts
from autonomedia.core.config import PLATFORM_META, settings
from autonomedia.core.database import store_idea
from autonomedia.core.platform import HANDLERS, _ensure_handlers_registered
from autonomedia.web import main as web_main
from autonomedia.web.app import app
from autonomedia.web.routers import ideas as ideas_router
from autonomedia.web.routers import schedule as schedule_router


@pytest.fixture
def client() -> TestClient:
    # No lifespan and no init_db: the first query opens and migrates (A14).
    return TestClient(app)


# --- A7: input bounds ---------------------------------------------------------
def test_an_idea_over_the_length_limits_is_refused(client):
    long_topic = "t" * (ideas_router.IDEA_TOPIC_MAX_CHARS + 1)
    long_body = "b" * (ideas_router.IDEA_CONTENT_MAX_CHARS + 1)
    for body in (
        {"topic": long_topic, "content": "x"},
        {"topic": "t", "content": long_body},
    ):
        assert client.post("/api/ideas", json=body).status_code == 422


def test_an_idea_for_an_unknown_platform_is_refused(client):
    response = client.post(
        "/api/ideas",
        json={"topic": "t", "content": "x", "platforms": ["mastodon", "myspace"]},
    )
    assert response.status_code == 422
    assert "myspace" in response.text


def test_the_idea_list_limit_is_clamped(client, monkeypatch):
    seen = {}

    async def fake(status, **kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(ideas_router, "async_get_ideas_by_status", fake)
    assert client.get("/api/ideas?limit=1000000&offset=-5").json() == []
    assert seen["limit"] == ideas_router.IDEAS_LIST_MAX_LIMIT
    assert seen["offset"] == 0
    client.get("/api/ideas?limit=-1")
    assert seen["limit"] == 1


# --- A15: probes are POSTs ------------------------------------------------------
def test_the_schedule_probe_is_a_post(client, monkeypatch):
    calls = []

    async def fake_check_all():
        calls.append(1)
        return [{"platform": "mastodon", "live": True}]

    monkeypatch.setattr(schedule_router, "check_all", fake_check_all)

    assert client.get("/api/schedule?probe=true").status_code == 405
    assert calls == []
    plain = client.get("/api/schedule")
    assert plain.status_code == 200 and plain.json()["health_probed"] is False
    probed = client.post("/api/schedule/probe")
    assert probed.status_code == 200 and probed.json()["health_probed"] is True
    assert calls == [1]


# --- A15: a failed draft does not echo the exception -----------------------------
def test_a_failed_draft_answers_a_generic_502(client, monkeypatch):
    idea_id = store_idea("Topic", "Body", ["mastodon"])

    async def boom(*args, **kwargs):
        raise RewriteError("secret gateway reply sk-123")

    monkeypatch.setattr(drafts, "rewrite_for_platform", boom)
    response = client.post(f"/api/ideas/{idea_id}/platforms/linkedin/draft")
    assert response.status_code == 502
    assert "sk-123" not in response.text
    assert "draft generation failed" in response.json()["detail"]


# --- A15: docs need an opt-in ---------------------------------------------------
def test_api_docs_are_off_unless_turned_on(client, monkeypatch):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
    monkeypatch.setenv("AUTONOMEDIA_API_DOCS", "1")
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200


# --- A15: the gateway key ---------------------------------------------------------
def test_the_openai_key_is_used_only_with_the_openai_base_url(monkeypatch):
    monkeypatch.delenv("FREELLMAPI_API_KEY", raising=False)
    monkeypatch.delenv("FREELLMAPI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-shell")
    assert settings.freellmapi_api_key == ""  # default local gateway: not sent
    monkeypatch.setenv("FREELLMAPI_BASE_URL", "http://localhost:3001/v1")
    assert settings.freellmapi_api_key == ""
    monkeypatch.delenv("FREELLMAPI_BASE_URL")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://llm.example.com/v1")
    assert settings.freellmapi_api_key == "sk-shell"  # the pair, on purpose
    monkeypatch.setenv("FREELLMAPI_API_KEY", "own")
    assert settings.freellmapi_api_key == "own"


# --- A15: binding beyond loopback needs an opt-in ---------------------------------
def test_a_non_loopback_bind_is_refused_without_the_opt_in(monkeypatch, capsys):
    def never(*args, **kwargs):
        raise AssertionError("the server must not start")

    monkeypatch.setattr(web_main.uvicorn, "run", never)
    monkeypatch.setattr(web_main, "load_settings", lambda: None)
    monkeypatch.setenv("AUTONOMEDIA_HOST", "0.0.0.0")
    monkeypatch.delenv("AUTONOMEDIA_ALLOW_REMOTE_BIND", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        web_main.main()
    assert exit_info.value.code == 2
    assert "AUTONOMEDIA_ALLOW_REMOTE_BIND" in capsys.readouterr().err


def test_the_remote_bind_opt_in_is_read_from_the_environment(monkeypatch):
    monkeypatch.delenv("AUTONOMEDIA_ALLOW_REMOTE_BIND", raising=False)
    assert settings.allow_remote_bind is False
    monkeypatch.setenv("AUTONOMEDIA_ALLOW_REMOTE_BIND", "1")
    assert settings.allow_remote_bind is True


# --- A18: handler platform names --------------------------------------------------
def test_every_handler_names_its_platform_key():
    _ensure_handlers_registered()
    assert HANDLERS
    for key, handler in HANDLERS.items():
        name = handler.get_platform_name(handler.__new__(handler))
        assert name == key, handler.__name__
        assert name in PLATFORM_META
