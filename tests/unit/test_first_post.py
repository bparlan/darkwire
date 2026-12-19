"""P2.4 preparation: the supervised first post, as a checklist and a gate.

* Each platform's checklist is derived from what already happened: connected,
  checked live, composer check, an approved draft, a published post with a
  link, and the operator's confirmation.
* Confirmation is allowed only once a published post with a link exists; it
  is stored as a lasting flag (``runtime_flags``) and recorded as an event.
* Until a platform is confirmed the scheduler never publishes there
  automatically; a manual "Publish now" still works, because that is how the
  first post happens.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import rail, scheduler
from autonomedia.browser.session import write_session
from autonomedia.cli import main as cli_main
from autonomedia.core import events, first_post, sessions
from autonomedia.core.config import settings
from autonomedia.core.database import (
    approve_content,
    get_pool,
    init_db,
    record_compose,
    runtime_flag,
    save_content,
    store_idea,
)
from autonomedia.publish import preflight as publish_mod
from autonomedia.web.app import app

pytestmark = pytest.mark.first_post_gate


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    init_db()


def _approved(platform: str) -> tuple[str, str]:
    idea_id = store_idea("Topic", "Body", [platform])
    content_id = save_content(idea_id, platform, f"Draft for {platform}.")["id"]
    approve_content(content_id)
    old = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    get_pool().execute(
        "UPDATE contents SET approved_at = ? WHERE id = ?", (old, content_id)
    )
    get_pool().commit()
    return idea_id, content_id


def _published(idea_id: str, content_id: str, platform: str, url: str | None) -> None:
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "published_url, last_posted_at) VALUES (?, ?, 'published', ?, ?, ?)",
        (idea_id, platform, content_id, url, datetime.now(UTC).isoformat()),
    )
    get_pool().commit()


def _steps(platform: str) -> dict[str, dict]:
    return {step["key"]: step for step in first_post.checklist(platform)["steps"]}


# --- the checklist --------------------------------------------------------------------
def test_a_fresh_platform_starts_at_connect():
    checklist = first_post.checklist("bluesky")

    assert [step["key"] for step in checklist["steps"]] == list(first_post.STEPS)
    assert not any(step["done"] for step in checklist["steps"])
    assert checklist["next"] == "connected"
    assert checklist["confirmed"] is False
    assert checklist["can_confirm"] is False


def test_each_step_is_derived_from_what_already_happened():
    write_session(settings.profile_dir("bluesky"), "@me")
    sessions.record_probes([{"platform": "bluesky", "live": True}])
    idea_id, content_id = _approved("bluesky")
    record_compose(idea_id, "bluesky", success=True, content_id=content_id)

    steps = _steps("bluesky")

    assert steps["connected"]["done"] and steps["checked"]["done"]
    assert steps["composer"]["done"] and steps["approved"]["done"]
    assert not steps["published"]["done"]
    assert first_post.checklist("bluesky")["next"] == "published"


def test_a_connect_alone_is_not_a_live_check():
    write_session(settings.profile_dir("bluesky"), "@me")
    steps = _steps("bluesky")
    assert steps["connected"]["done"] is True
    assert steps["checked"]["done"] is False


def test_a_published_post_without_a_link_is_not_proof():
    idea_id, content_id = _approved("bluesky")
    _published(idea_id, content_id, "bluesky", None)
    assert _steps("bluesky")["published"]["done"] is False
    assert first_post.checklist("bluesky")["can_confirm"] is False


def test_a_published_post_with_a_link_can_be_confirmed():
    idea_id, content_id = _approved("bluesky")
    _published(idea_id, content_id, "bluesky", "https://bsky.app/profile/me/post/1")

    checklist = first_post.checklist("bluesky")

    assert checklist["steps"][-2]["evidence"] == "https://bsky.app/profile/me/post/1"
    assert checklist["can_confirm"] is True


def test_a_published_post_proves_the_composer_without_a_separate_check():
    """Live, Dec 2026: X published straight away and still asked for a check."""
    idea_id, content_id = _approved("x")
    _published(idea_id, content_id, "x", "https://x.com/me/status/1")

    composer = _steps("x")["composer"]

    assert composer["done"] is True
    assert composer["detail"] == "the published post used it"


# --- confirming -----------------------------------------------------------------------
def test_confirm_is_refused_without_proof():
    with pytest.raises(first_post.NotReady, match="no published post"):
        first_post.confirm("bluesky")
    assert first_post.confirmed("bluesky") is None


def test_confirm_stores_a_lasting_flag_and_an_event():
    idea_id, content_id = _approved("bluesky")
    url = "https://bsky.app/profile/me/post/1"
    _published(idea_id, content_id, "bluesky", url)

    record = first_post.confirm("bluesky")

    assert record["url"] == url
    assert json.loads(runtime_flag("first_post:bluesky"))["url"] == url
    assert first_post.checklist("bluesky")["confirmed"] is True
    event = events.latest("platform.confirmed", platform="bluesky")
    assert event["data"]["url"] == url


def test_undo_removes_the_confirmation():
    idea_id, content_id = _approved("bluesky")
    _published(idea_id, content_id, "bluesky", "https://bsky.app/p/1")
    first_post.confirm("bluesky")

    first_post.unconfirm("bluesky", reason="wrong account")

    assert first_post.confirmed("bluesky") is None
    assert events.latest("platform.unconfirmed", platform="bluesky")["data"] == {
        "reason": "wrong account"
    }


# --- the gate -------------------------------------------------------------------------
def test_the_scheduler_does_not_publish_on_an_unconfirmed_platform():
    _idea_id, content_id = _approved("bluesky")
    write_session(settings.profile_dir("bluesky"), "@me")

    row = next(
        r for r in scheduler.schedule_view()["rows"] if r["content_id"] == content_id
    )

    assert row["blocks"] == ["first post not confirmed"]
    assert row["next_action"] == (
        "Publish one post by hand, look at it, then confirm it in Platforms."
    )


async def test_the_tick_skips_an_unconfirmed_platform_and_uses_a_confirmed_one():
    _approved("bluesky")
    idea_id, content_id = _approved("mastodon")
    for platform in ("bluesky", "mastodon"):
        write_session(settings.profile_dir(platform), "@me")
    _published(idea_id, content_id, "mastodon", "https://m.example/@me/1")
    first_post.confirm("mastodon")
    get_pool().execute("DELETE FROM post_history")  # the queue is due again
    get_pool().commit()
    published: list[str] = []

    async def publisher(cid, _trigger):
        published.append(cid)
        return {"outcome": "published"}

    await scheduler.run_tick(mode="live", publisher=publisher)

    assert published == [content_id]


def test_a_manual_publish_is_not_blocked_by_the_gate():
    _idea_id, content_id = _approved("bluesky")
    write_session(settings.profile_dir("bluesky"), "@me")

    content, _idea = publish_mod.check_publish_ready(content_id)

    assert content["id"] == content_id


# --- surfaces -------------------------------------------------------------------------
def test_rail_marks_a_ready_but_unconfirmed_platform_amber():
    write_session(settings.profile_dir("bluesky"), "@me")
    bluesky = next(
        p for p in rail.rail_payload()["platforms"] if p["platform"] == "bluesky"
    )
    assert (bluesky["signal"], bluesky["reason"]) == (
        "amber",
        "first post not confirmed",
    )


def test_api_lists_checklists_in_the_plan_order_and_confirms():
    client = TestClient(app)
    listed = client.get("/api/first-post").json()
    assert [item["platform"] for item in listed] == list(first_post.ORDER)

    assert client.post("/api/first-post/bluesky/confirm").status_code == 409
    idea_id, content_id = _approved("bluesky")
    _published(idea_id, content_id, "bluesky", "https://bsky.app/p/1")
    body = client.post("/api/first-post/bluesky/confirm").json()
    assert body["confirmed"] is True
    assert client.post("/api/first-post/bluesky/unconfirm").json()["confirmed"] is False
    assert client.get("/api/first-post/myspace").status_code == 404


def test_cli_prints_the_checklist_and_confirms(monkeypatch, capsys):
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    monkeypatch.setattr(cli_main, "configure_logging", lambda *a, **k: None)

    cli_main.main(["first-post", "bluesky"])
    out = capsys.readouterr().out
    assert "bluesky" in out and "next: connected" in out

    idea_id, content_id = _approved("bluesky")
    _published(idea_id, content_id, "bluesky", "https://bsky.app/p/1")
    cli_main.main(["first-post", "bluesky", "--confirm"])
    assert first_post.confirmed("bluesky") is not None
