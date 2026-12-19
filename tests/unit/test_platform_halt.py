"""P2.2: a failure halts its own platform, not all publishing (decision D6).

* Signed out, an ambiguous outcome, an interrupted attempt and three failures
  in a day halt only the platform involved (``runtime_flags`` ``halt:<p>``).
* The operator's "Halt now" and the CLI ``halt`` stay global.
* A halted platform's rows are blocked; other platforms keep publishing, and
  the loop keeps ticking. Clearing is per platform.
* The rail, the schedule view, the API and the CLI all name the halted
  platforms; events carry the platform.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import rail, scheduler
from autonomedia.browser.session import write_session
from autonomedia.cli import main as cli_main
from autonomedia.core import events
from autonomedia.core.config import settings
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    clear_halt,
    finish_publish_attempt,
    get_pool,
    halt_platform,
    init_db,
    mark_stale_attempts,
    platform_halts,
    runtime_flag,
    save_content,
    store_idea,
)
from autonomedia.core.status import FAILED, NEEDS_AUTH, NEEDS_REVIEW
from autonomedia.web.app import app


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    init_db()


def _due(platform: str) -> str:
    """An approved content row on ``platform``, due now, with a fresh session."""
    write_session(settings.profile_dir(platform), "@me")
    idea_id = store_idea("Topic", "Body", [platform])
    content_id = save_content(idea_id, platform, f"Draft for {platform}.")["id"]
    approve_content(content_id)
    old = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    get_pool().execute(
        "UPDATE contents SET approved_at = ? WHERE id = ?", (old, content_id)
    )
    get_pool().commit()
    return content_id


def _row(view: dict, content_id: str) -> dict:
    return next(row for row in view["rows"] if row["content_id"] == content_id)


# --- automatic halts are per platform -------------------------------------------
@pytest.mark.parametrize("status", [NEEDS_AUTH, NEEDS_REVIEW])
def test_a_blocking_outcome_halts_only_its_platform(status):
    content_id = _due("mastodon")
    attempt = claim_content_for_publish(content_id)
    finish_publish_attempt(attempt, content_id, status, error="looked wrong")

    assert platform_halts() == {"mastodon": "looked wrong"}
    assert runtime_flag("halt") is None
    halted = events.latest("scheduler.halted")
    assert halted["platform"] == "mastodon"
    assert halted["data"]["reason"] == "looked wrong"


def test_a_transient_failure_halts_nothing():
    content_id = _due("mastodon")
    attempt = claim_content_for_publish(content_id)
    finish_publish_attempt(attempt, content_id, FAILED, error="timeout")
    assert platform_halts() == {}


def test_an_interrupted_attempt_halts_its_platform():
    content_id = _due("bluesky")
    attempt = claim_content_for_publish(content_id)
    get_pool().execute(
        "UPDATE post_history SET created_at = datetime('now', '-1 hour') WHERE id = ?",
        (attempt,),
    )
    get_pool().commit()

    mark_stale_attempts()

    assert platform_halts() == {
        "bluesky": "an interrupted publish attempt needs review"
    }
    assert runtime_flag("halt") is None


async def test_three_failures_in_a_day_halt_the_platform():
    _due("mastodon")

    async def failing(cid, _trigger):
        attempt = claim_content_for_publish(cid)
        finish_publish_attempt(attempt, cid, FAILED, error="boom")
        return {"outcome": FAILED}

    for _ in range(3):
        await scheduler.run_tick(mode="live", publisher=failing)

    assert platform_halts() == {"mastodon": "content failed three times today"}
    assert runtime_flag("halt") is None


# --- the queue keeps going elsewhere ---------------------------------------------
def test_a_halted_platform_is_blocked_and_the_others_are_not():
    halted = _due("mastodon")
    fine = _due("bluesky")
    halt_platform("mastodon", "signed out")

    view = scheduler.schedule_view()

    assert _row(view, halted)["blocks"][0] == "platform halted: signed out"
    assert _row(view, halted)["next_action"] == "Clear the mastodon halt in Scheduler."
    assert _row(view, fine)["eligible"] is True
    assert view["platform_halts"] == {"mastodon": "signed out"}
    assert view["halted"] is None


async def test_the_tick_publishes_on_another_platform_while_one_is_halted():
    _due("mastodon")
    fine = _due("bluesky")
    halt_platform("mastodon", "signed out")
    published: list[str] = []

    async def publisher(cid, _trigger):
        published.append(cid)
        return {"outcome": "published"}

    await scheduler.run_tick(mode="live", publisher=publisher)

    assert published == [fine]


def test_the_global_halt_still_blocks_everything():
    _due("bluesky")
    scheduler.halt_scheduler("operator stop")
    view = scheduler.schedule_view()
    assert all("halted: operator stop" in row["blocks"] for row in view["rows"])


# --- clearing --------------------------------------------------------------------
def test_clearing_one_platform_leaves_the_others():
    halt_platform("mastodon", "a")
    halt_platform("bluesky", "b")
    scheduler.halt_scheduler("global")

    clear_halt("mastodon")

    assert platform_halts() == {"bluesky": "b"}
    assert runtime_flag("halt") == "global"
    resumed = events.latest("scheduler.resumed")
    assert resumed["platform"] == "mastodon"


def test_clear_without_a_platform_clears_only_the_global_halt():
    halt_platform("mastodon", "a")
    scheduler.halt_scheduler("global")
    clear_halt()
    assert runtime_flag("halt") is None
    assert platform_halts() == {"mastodon": "a"}


# --- surfaces ------------------------------------------------------------------------
def test_rail_names_the_halted_platform():
    _due("mastodon")
    _due("bluesky")
    halt_platform("mastodon", "signed out")

    payload = rail.rail_payload()
    signals = {p["platform"]: p for p in payload["platforms"]}

    assert (signals["mastodon"]["signal"], signals["mastodon"]["reason"]) == (
        "red",
        "halted: signed out",
    )
    assert signals["bluesky"]["signal"] == "green"
    assert payload["scheduler"]["platform_halts"] == {"mastodon": "signed out"}
    assert payload["scheduler"]["halted"] is None


def test_api_halts_and_clears_one_platform():
    client = TestClient(app)

    assert client.post(
        "/api/schedule/halt", json={"reason": "check it", "platform": "bluesky"}
    ).json() == {"halted": "check it", "platform": "bluesky"}
    assert client.get("/api/schedule").json()["platform_halts"] == {
        "bluesky": "check it"
    }
    assert client.post(
        "/api/schedule/clear-halt", json={"platform": "bluesky"}
    ).json() == {"halted": False, "platform": "bluesky"}
    assert platform_halts() == {}
    assert (
        client.post("/api/schedule/halt", json={"platform": "myspace"}).status_code
        == 422
    )


def test_api_clear_without_a_body_clears_the_global_halt():
    client = TestClient(app)
    client.post("/api/schedule/halt", json={"reason": "all stop"})
    assert client.post("/api/schedule/clear-halt").json() == {
        "halted": False,
        "platform": None,
    }
    assert runtime_flag("halt") is None


def test_cli_halts_and_clears_one_platform(monkeypatch, capsys):
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    monkeypatch.setattr(cli_main, "configure_logging", lambda *a, **k: None)

    cli_main.main(["halt", "--platform", "x", "manual check"])
    assert platform_halts() == {"x": "manual check"}
    cli_main.main(["clear-halt", "--platform", "x"])
    assert platform_halts() == {}
    assert "x" in capsys.readouterr().out
