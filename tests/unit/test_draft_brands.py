"""Contract tests for brand tokens resolved into stored drafts.

The stored body is what gets typed into the composer, so a token must become
that platform's username before storage. A known brand with no handle on the
platform falls back to its display-name hashtag without a warning; only an
unknown key survives as a visible marker plus a warning. Re-rendering appends
a new spec, and the publish preflight refuses any body that still carries a
marker.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia.ai.freellmapi import Rewrite
from autonomedia.browser.session import write_session
from autonomedia.content import drafts
from autonomedia.content.drafts import ensure_draft, rerender_draft
from autonomedia.core import database
from autonomedia.core.config import settings
from autonomedia.publish import PublishConflict, check_publish_ready, run_publish
from autonomedia.web.main import app

MISSING = "⟨unresolved:"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "draft-brands.db"))
    database.close_connection()
    database.init_db()
    yield
    database.close_connection()


@pytest.fixture
def client(db) -> TestClient:
    return TestClient(app)


def _idea(body: str, platform: str = "mastodon") -> dict:
    idea_id = database.store_idea("Brand topic", body, [platform])
    idea = database.get_idea(idea_id)
    assert idea is not None
    return idea


def _brand(handle: str | None = "@OpenAI", platform: str = "mastodon") -> None:
    database.create_brand("openai")
    if handle is not None:
        database.set_brand_handle("openai", platform, handle)


# --- Resolution ------------------------------------------------------------


async def test_ensure_draft_resolves_the_stored_handle_before_storage(db):
    _brand()
    idea = _idea("Try {{brand:openai}} today")

    draft = await ensure_draft(idea, "mastodon")

    assert "@OpenAI" in draft["body"]
    assert "{{brand:openai}}" not in draft["body"]
    assert draft["warnings"] == []
    assert draft["chars"] == len(draft["body"])
    assert draft["limit"] == 500
    stored = database.latest_content(idea["id"], "mastodon")
    assert stored is not None
    assert stored["body"] == draft["body"]


@pytest.mark.parametrize(
    "token",
    [
        "{{brand:openai}}",
        "{{brand:OpenAI}}",
        "{{brand: OpenAI }}",
        "{{BRAND:openai}}",
    ],
)
async def test_supported_token_spellings_resolve_the_same_handle(db, token):
    _brand()
    idea = _idea(f"Try {token} today")

    draft = await ensure_draft(idea, "mastodon")

    assert "@OpenAI" in draft["body"]
    assert draft["warnings"] == []


async def test_missing_platform_handle_falls_back_to_the_display_name_hashtag(db):
    database.create_brand("kalshi", "Kalshi")
    idea = _idea("Try {{brand:kalshi}} today")

    draft = await ensure_draft(idea, "mastodon")

    assert "#Kalshi" in draft["body"]
    assert "{{brand:kalshi}}" not in draft["body"]
    assert MISSING not in draft["body"]
    assert draft["warnings"] == []


async def test_stored_baseline_hashtag_wins_over_the_display_name(db):
    database.create_brand("kalshi", "Kalshi HQ", hashtag="#PredictionMarket")
    idea = _idea("Try {{brand:kalshi}} today")

    draft = await ensure_draft(idea, "mastodon")

    assert "#PredictionMarket" in draft["body"]
    assert "#KalshiHQ" not in draft["body"]
    assert draft["warnings"] == []


async def test_fallback_hashtag_survives_a_rewrite_that_drops_it(db, monkeypatch):
    database.create_brand("kalshi", "Kalshi")
    idea = _idea("Try {{brand:kalshi}} today")

    async def dropping_rewrite(*args, **kwargs):
        return Rewrite("Try Kalshi today", "fake-provider", "fake-model")

    monkeypatch.setattr(drafts, "rewrite_for_platform", dropping_rewrite)

    draft = await ensure_draft(idea, "mastodon")

    assert draft["body"].count("#Kalshi") == 1
    assert "{{brand:" not in draft["body"]
    assert MISSING not in draft["body"]
    stored = database.latest_content(idea["id"], "mastodon")
    assert stored is not None
    assert stored["body"].count("#Kalshi") == 1
    assert "{{brand:" not in stored["body"]
    assert MISSING not in stored["body"]


KALSHI_HANDLES = {
    "linkedin": "kalshi-inc",
    "x": "@KalshiHQ",
    "threads": "@kalshi_threads",
}


@pytest.mark.parametrize(
    ("platform", "expected", "fallback"),
    [
        ("linkedin", KALSHI_HANDLES["linkedin"], False),
        ("x", KALSHI_HANDLES["x"], False),
        ("threads", KALSHI_HANDLES["threads"], False),
        ("mastodon", "#Kalshi", True),
        ("bluesky", "#Kalshi", True),
        ("facebook_pages", "#Kalshi", True),
    ],
)
async def test_platform_handle_wins_and_absent_handle_falls_back_to_hashtag(
    db, platform, expected, fallback
):
    database.create_brand("kalshi", "Kalshi")
    for present, handle in KALSHI_HANDLES.items():
        database.set_brand_handle("kalshi", present, handle)
    idea = _idea("Try {{brand:kalshi}} today", platform)

    draft = await ensure_draft(idea, platform)

    assert expected in draft["body"]
    assert ("#Kalshi" in draft["body"]) == fallback
    assert MISSING not in draft["body"]
    assert draft["warnings"] == []


async def test_unknown_brand_warns_instead_of_crashing(db):
    idea = _idea("Try {{brand:ghost}} today")

    draft = await ensure_draft(idea, "mastodon")

    assert f"{MISSING}ghost⟩" in draft["body"]
    assert draft["warnings"] == [
        {"token": "{{brand:ghost}}", "key": "ghost", "reason": "unknown"}
    ]


async def test_second_ensure_reuses_the_stored_row_instead_of_appending(db):
    _brand(handle=None)
    idea = _idea("Try {{brand:openai}} today")

    first = await ensure_draft(idea, "mastodon")
    second = await ensure_draft(idea, "mastodon")

    assert (second["id"], second["spec_id"]) == (first["id"], "v1")
    assert len(database.get_contents(idea["id"])) == 1


# --- Re-render -------------------------------------------------------------


async def test_rerender_appends_a_spec_from_the_current_handle(db):
    _brand(handle="@old")
    idea = _idea("Try {{brand:openai}} today")
    first = await ensure_draft(idea, "mastodon")
    database.set_brand_handle("openai", "mastodon", "@new")

    second = await rerender_draft(idea, "mastodon")

    assert first["spec_id"] == "v1"
    assert "@old" in first["body"]
    assert second["spec_id"] == "v2"
    assert second["id"] != first["id"]
    assert "@new" in second["body"]
    assert "@old" not in second["body"]
    stored = database.get_contents(idea["id"])
    assert [(row["spec_id"], row["id"]) for row in stored] == [
        ("v1", first["id"]),
        ("v2", second["id"]),
    ]
    assert database.latest_content(idea["id"], "mastodon")["body"] == second["body"]


def test_rerender_endpoint_appends_a_spec_and_uses_the_latest_handle(client):
    database.create_brand("openai", "OpenAI")
    idea_id = database.store_idea(
        "Brand topic", "Try {{brand:openai}} today", ["mastodon"]
    )

    first = client.post(f"/api/contents/{idea_id}/mastodon/rerender")
    database.set_brand_handle("openai", "mastodon", "@OpenAI")
    second = client.post(f"/api/contents/{idea_id}/mastodon/rerender")

    assert first.status_code == 201
    assert first.json()["spec_id"] == "v1"
    assert "#OpenAI" in first.json()["body"]
    assert "@OpenAI" not in first.json()["body"]
    assert MISSING not in first.json()["body"]
    assert first.json()["warnings"] == []
    assert second.status_code == 201
    assert second.json()["spec_id"] == "v2"
    assert "@OpenAI" in second.json()["body"]
    assert "#OpenAI" not in second.json()["body"]
    assert [row["spec_id"] for row in database.get_contents(idea_id)] == [
        "v1",
        "v2",
    ]


def test_rerender_unknown_idea_or_platform_is_not_found(client):
    missing = "00000000-0000-0000-0000-000000000000"
    idea_id = database.store_idea("Brand topic", "Body.", ["mastodon"])

    unknown_idea = client.post(f"/api/contents/{missing}/mastodon/rerender")
    unknown_platform = client.post(f"/api/contents/{idea_id}/myspace/rerender")

    assert unknown_idea.status_code == 404
    assert unknown_idea.json()["detail"] == f"unknown idea: {missing}"
    assert unknown_platform.status_code == 404
    assert unknown_platform.json()["detail"] == "unknown platform: myspace"


def test_contents_list_surfaces_a_stored_unresolved_marker(client):
    idea_id = database.store_idea(
        "Brand topic", "Try {{brand:openai}} today", ["mastodon"]
    )
    stored = database.save_content(idea_id, "mastodon", f"Try {MISSING}openai⟩ today")

    row = client.get("/api/contents", params={"idea_id": idea_id}).json()[0]

    assert row["id"] == stored["id"]
    assert row["chars"] == len(row["body"])
    assert row["limit"] == 500
    assert row["warnings"] == [
        {
            "token": f"{MISSING}openai⟩",
            "key": "openai",
            "reason": "unresolved",
        }
    ]


# --- Publish gate ----------------------------------------------------------


async def test_publish_refuses_a_body_with_an_unresolved_marker(
    db, tmp_path, monkeypatch
):
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_MIN_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    monkeypatch.setenv("MASTODON_BROWSER_DATA_DIR", str(tmp_path / "mastodon"))
    write_session(settings.profile_dir("mastodon"), "@operator")
    idea_id = database.store_idea(
        "Brand topic", "Try {{brand:openai}} today", ["mastodon"]
    )
    content_id = database.save_content(
        idea_id, "mastodon", f"Try {MISSING}openai⟩ today"
    )["id"]
    database.approve_content(content_id)

    with pytest.raises(PublishConflict, match="unresolved brand token"):
        check_publish_ready(content_id)

    result = await run_publish(content_id)

    assert result["outcome"] == "rejected"
    assert "unresolved brand token" in result["error"]
    assert database.get_post_history(idea_id) == []
