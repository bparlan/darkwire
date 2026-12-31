"""M49S1: an audience for each platform, saved by the operator.

* Nothing is on by itself, and earlier versions are kept.
* A platform with an audience gets its own text; the others go on sharing.
* Without a model nothing changes: no text is split off for no reason.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions, refresh, review_steps
from autonomedia.ai import freellmapi
from autonomedia.ai.freellmapi import Rewrite
from autonomedia.content import audiences, drafts, texts
from autonomedia.core import events, jobs
from autonomedia.core.config import PLATFORM_META, registry
from autonomedia.core.database import (
    AUDIENCE_MAX_CHARS,
    approve_content,
    get_idea,
    get_pool,
    init_db,
    save_audience,
    save_content,
    saved_audiences,
    store_idea,
)
from autonomedia.web.main import app

LINK = "https://start.example.com/page"
ON = ["mastodon", "bluesky", "x", "linkedin"]


@pytest.fixture(autouse=True)
def db():
    init_db()
    registry.save({"publishable_platforms": ON})


@pytest.fixture
def model(monkeypatch):
    """A stand-in writer for shared and own texts; returns what it was asked."""
    asked: list[dict] = []

    async def shared(size, platforms, content, *, audience="", avoid=None, **_rest):
        asked.append({"for": list(platforms), "audience": audience, "avoid": avoid})
        return Rewrite(f"Shared words, take {len(asked)}.", "freellmapi", "m")

    async def single(platform, content, *, audience="", avoid=None, **_rest):
        asked.append({"for": [platform], "audience": audience, "avoid": avoid})
        return Rewrite(f"Words for {platform}, take {len(asked)}.", "freellmapi", "m")

    monkeypatch.setattr(freellmapi, "enabled", lambda: True)
    monkeypatch.setattr(refresh, "model_enabled", lambda: True)
    monkeypatch.setattr(texts, "rewrite_shared", shared)
    monkeypatch.setattr(drafts, "rewrite_for_platform", single)
    return asked


def idea(platforms=("mastodon", "bluesky", "x")) -> dict:
    idea_id = store_idea("Topic", "My own words.", list(platforms), kind="recurring")
    get_pool().execute("UPDATE ideas SET link_url = ? WHERE id = ?", (LINK, idea_id))
    get_pool().commit()
    found = get_idea(idea_id)
    assert found is not None
    return found


def draft_all(row: dict, platforms) -> dict[str, dict]:
    async def run():
        return {name: await drafts.ensure_draft(row, name) for name in platforms}

    return asyncio.run(run())


# --- saving ----------------------------------------------------------------------
def test_every_platform_has_a_suggestion_and_none_is_on():
    assert set(audiences.SUGGESTIONS) == set(PLATFORM_META)
    assert all(
        len(s.text) <= AUDIENCE_MAX_CHARS for s in audiences.SUGGESTIONS.values()
    )
    assert saved_audiences() == {}
    assert all(row["text"] == "" for row in audiences.overview()["platforms"])


def test_saving_changing_and_turning_off_keeps_the_versions():
    client = TestClient(app)

    def put(text: str) -> dict:
        answer = client.put("/api/audiences/x", json={"text": text})
        assert answer.status_code == 200
        return answer.json()

    assert put("  First\n words ")["text"] == "First words"
    put("Second words")
    put("Second words")  # the same again is no new version
    off = put("")
    assert (off["text"], off["saved_at"]) == ("", None)
    assert [row["text"] for row in off["earlier"]] == ["Second words", "First words"]
    back = put("First words")
    assert [row["text"] for row in back["earlier"]] == ["Second words"]
    assert saved_audiences() == {"x": "First words"}
    assert len(events.recent(10, kinds=["audience.saved"])) == 4


def test_a_wrong_platform_or_a_long_text_is_refused():
    client = TestClient(app)
    assert client.put("/api/audiences/myspace", json={"text": "a"}).status_code == 404
    long = "a" * (AUDIENCE_MAX_CHARS + 1)
    assert client.put("/api/audiences/x", json={"text": long}).status_code == 422
    assert saved_audiences() == {}


def test_an_agent_may_read_audiences_only():
    save_audience("x", "Fast scrollers")
    rows = actions.run("audiences.list", {}, origin="agent")["platforms"]
    assert {r["platform"]: r["text"] for r in rows}["x"] == "Fast scrollers"
    assert [a for a in actions.ACTIONS if a.startswith("audiences.")] == [
        "audiences.list"
    ]


# --- which text a platform gets ----------------------------------------------------
def test_a_platform_with_an_audience_leaves_the_shared_text(model):
    save_audience("bluesky", "Curious people")
    made = draft_all(idea(), ("mastodon", "bluesky", "x"))

    assert [(call["for"], call["audience"]) for call in model] == [
        (["mastodon", "x"], ""),
        (["bluesky"], "Curious people"),
    ]
    assert made["bluesky"]["text_id"] is None
    assert made["mastodon"]["text_id"] == made["x"]["text_id"] is not None
    (step,) = review_steps.steps()
    assert step["shareable"] == []  # its own text is no reason to join them


def test_without_a_model_an_audience_changes_nothing(model, monkeypatch):
    save_audience("bluesky", "Curious people")
    monkeypatch.setattr(freellmapi, "enabled", lambda: False)
    made = draft_all(idea(), ("mastodon", "bluesky", "x"))
    assert len({row["text_id"] for row in made.values()}) == 1


async def test_new_versions_of_a_shared_card_split_by_audience(model):
    row = idea()
    old = {
        name: save_content(row["id"], name, f"Old. {LINK}")["id"]
        for name in ("mastodon", "bluesky")
    }
    save_audience("bluesky", "Curious people")
    save_audience("x", "Fast scrollers")

    result = await texts.write_texts(
        row, texts.rows_of(row["id"], old.values()), fill=True
    )

    assert result["failed"] == []
    assert {c["platform"]: c["old"] for c in result["changed"]} == {**old, "x": None}
    assert sorted((c["for"], c["audience"]) for c in model) == [
        (["bluesky"], "Curious people"),
        (["mastodon"], ""),
        (["x"], "Fast scrollers"),
    ]


async def test_a_refresh_is_written_for_each_audience(model):
    row = idea()
    for name in ("mastodon", "bluesky", "x"):
        content_id = save_content(row["id"], name, f"Old words. {LINK}")["id"]
        approve_content(content_id)
        at = datetime.now(UTC) - timedelta(days=60)
        get_pool().execute(
            "INSERT INTO post_history (idea_id, platform, status, content_id, "
            "last_posted_at) VALUES (?, ?, 'published', ?, ?)",
            (row["id"], name, content_id, at.isoformat()),
        )
        get_pool().commit()
    save_audience("bluesky", "Curious people")

    assert refresh.plan()["queued"] == 2
    for _ in range(2):
        job = jobs.claim_next(refresh.JOB_KIND)
        assert "drafts" in await refresh.handle(job)
        jobs.finish(job["id"])

    assert sorted((c["for"], c["audience"]) for c in model) == [
        (["bluesky"], "Curious people"),
        (["mastodon", "x"], ""),
    ]
    assert refresh.plan()["due"] == 0
    # The Bluesky words are stored on its draft only, never as a shared text.
    assert get_pool().execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 1


# --- what the model reads ----------------------------------------------------------
@pytest.mark.parametrize("shared", [True, False])
async def test_the_prompt_names_the_audience_and_that_it_is_no_source(
    monkeypatch, shared
):
    monkeypatch.setattr(freellmapi, "enabled", lambda: True)
    monkeypatch.setenv("FREELLMAPI_API_KEY", "test-key")
    asked: list[str] = []

    async def complete(_client, *, messages, **_rest):
        asked.append(messages[-1]["content"])
        return "A post.", "m"

    async def measure(text: str) -> tuple[int, int]:
        return len(text), 400

    monkeypatch.setattr(freellmapi, "_complete", complete)
    for audience in ("Curious people", ""):
        if shared:
            await freellmapi.rewrite_shared(
                "short", ["bluesky"], "Notes", measure=measure, audience=audience
            )
        else:
            await freellmapi.rewrite_for_platform("bluesky", "Notes", audience=audience)

    assert "tone: Curious people\n" in asked[0] and "It is no source" in asked[0]
    assert "Audience" not in asked[1]
