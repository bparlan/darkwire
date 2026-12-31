"""P1.3: a scheduler heartbeat and one ``GET /api/rail`` payload.

* Every pass of the loop writes a heartbeat (time, loop state, pid); the rail
  calls the scheduler ``stale`` when the beat is older than two ticks plus
  the publish grace, and ``stopped`` after a clean stop.
* ``/api/rail`` answers everything the left panel shows in one request:
  version, mode, safe mode, scheduler state, next up, one signal per
  platform with today/cap, counts, alerts and the last events.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import __version__, rail, scheduler
from autonomedia.browser.session import write_session
from autonomedia.core import events, sessions, timeutil
from autonomedia.core.config import CONNECTABLE_PLATFORMS, settings
from autonomedia.core.database import (
    approve_content,
    get_pool,
    init_db,
    runtime_flag,
    save_content,
    set_runtime_flag,
    store_idea,
)
from autonomedia.web.app import app


@pytest.fixture(autouse=True)
def _profiles(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    init_db()


def _content(platform: str = "mastodon", *, approved: bool = True) -> str:
    idea_id = store_idea("Topic", "Base content.", [platform])
    content_id = save_content(idea_id, platform, "Draft body.")["id"]
    if approved:
        approve_content(content_id)
    return content_id


def _beat_at(when: datetime, state: str = "ticked") -> None:
    set_runtime_flag(
        "heartbeat", json.dumps({"ts": when.isoformat(), "state": state, "pid": 1})
    )


def _platform(payload: dict, name: str) -> dict:
    return next(item for item in payload["platforms"] if item["platform"] == name)


# --- heartbeat ------------------------------------------------------------------
async def test_every_loop_pass_beats_with_its_state(monkeypatch):
    monkeypatch.setenv("SCHEDULER_MODE", "off")
    stop = asyncio.Event()

    async def one_pass(_stop, _seconds):
        stop.set()

    monkeypatch.setattr(scheduler.loop, "_pause", one_pass)
    await scheduler.run_scheduler(stop=stop)

    beat = json.loads(runtime_flag("heartbeat"))
    assert beat["state"] == "stopped"  # the clean stop is the last beat
    assert beat["pid"] > 0


async def test_a_halted_loop_still_beats(monkeypatch):
    set_runtime_flag("halt", "review me")
    seen: list[str] = []
    stop = asyncio.Event()

    async def one_pass(_stop, _seconds):
        seen.append(json.loads(runtime_flag("heartbeat"))["state"])
        stop.set()

    monkeypatch.setattr(scheduler.loop, "_pause", one_pass)
    await scheduler.run_scheduler(mode="dry", stop=stop)

    assert seen == ["halted"]


def test_scheduler_state_from_the_heartbeat():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    tick = settings.sched_tick_seconds

    assert rail.scheduler_state(None, now)["state"] == "never"
    _beat_at(now - timedelta(seconds=tick))
    assert rail.scheduler_state(runtime_flag("heartbeat"), now)["state"] == "running"
    _beat_at(now - timedelta(seconds=2 * tick + timeutil.HEARTBEAT_GRACE_SECONDS + 1))
    stale = rail.scheduler_state(runtime_flag("heartbeat"), now)
    assert stale["state"] == "stale"
    assert stale["age_seconds"] > 2 * tick
    _beat_at(now - timedelta(seconds=5), state="stopped")
    assert rail.scheduler_state(runtime_flag("heartbeat"), now)["state"] == "stopped"
    assert rail.scheduler_state("not json", now)["state"] == "never"


# --- payload ----------------------------------------------------------------------
def test_rail_payload_shape():
    payload = rail.rail_payload()

    assert payload["version"] == __version__
    assert payload["mode"]["value"] in ("off", "dry", "live")
    assert payload["safe_mode"] is False
    assert payload["launched_by"] == "hand"
    assert payload["timezone"] == settings.timezone  # the panel shows local times
    assert {item["platform"] for item in payload["platforms"]} == set(
        CONNECTABLE_PLATFORMS
    )
    assert set(payload["counts"]) == {
        "needs_approval",
        "review_ideas",
        "approved_queue",
        "recurring_overdue",
        "runway_days",
        "reserve_missing",
        "inbox_unread",
        "suggestions_open",
        "veto_waiting",
    }
    assert payload["counts"]["recurring_overdue"] == 0  # no recurring ideas yet
    assert payload["counts"]["reserve_missing"] == 0
    assert payload["window"]["always"] is True  # tests post at any time (P5.1)
    assert isinstance(payload["alerts"], list)  # rule hits: test_alerts.py
    assert payload["incidents"] == []
    assert isinstance(payload["activity"], list)


def test_counts_drafts_waiting_and_the_approved_queue():
    _content("mastodon", approved=False)
    _content("bluesky", approved=True)
    _content("bluesky", approved=True)

    counts = rail.rail_payload()["counts"]

    assert counts["needs_approval"] == 1
    assert counts["approved_queue"] == 2


def test_next_up_is_the_soonest_running_row():
    content_id = _content("bluesky")
    old = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    get_pool().execute(
        "UPDATE contents SET approved_at = ? WHERE id = ?", (old, content_id)
    )
    get_pool().commit()

    next_up = rail.rail_payload()["next_up"]

    assert next_up["content_id"] == content_id
    assert next_up["platform"] == "bluesky"
    assert next_up["idea_topic"] == "Topic"
    assert next_up["at"]
    assert next_up["eligible"] is False  # no session: blocked, still shown
    assert next_up["blocked_reason"] == "session is not connected"


def test_platform_signals():
    write_session(settings.profile_dir("mastodon"), "@me")
    write_session(settings.profile_dir("bluesky"), "@me")
    sessions.record_probes(
        [
            {"platform": "mastodon", "live": True, "reason": "ok"},
            {"platform": "bluesky", "live": False, "reason": "signed out"},
        ]
    )

    payload = rail.rail_payload()

    assert _platform(payload, "mastodon")["signal"] == "green"
    bluesky = _platform(payload, "bluesky")
    assert bluesky["signal"] == "red"
    assert bluesky["reason"] == "the platform refused the session"
    assert bluesky["session"] == "expired"
    linkedin = _platform(payload, "linkedin")  # not in PUBLISH_PLATFORMS
    assert linkedin["signal"] == "grey"
    assert linkedin["reason"] == "turned off"


def test_a_fresh_connect_is_green_and_an_old_one_amber():
    write_session(settings.profile_dir("mastodon"), "@me")
    write_session(
        settings.profile_dir("bluesky"),
        "@me",
        now=datetime.now(UTC) - timedelta(hours=30),
    )

    payload = rail.rail_payload()

    assert _platform(payload, "mastodon")["signal"] == "green"
    bluesky = _platform(payload, "bluesky")
    assert bluesky["signal"] == "amber"
    assert bluesky["reason"].startswith("not verified for")


def test_a_missing_session_is_red_and_the_halt_turns_everything_red():
    assert _platform(rail.rail_payload(), "mastodon")["signal"] == "red"

    write_session(settings.profile_dir("mastodon"), "@me")
    sessions.record_probes([{"platform": "mastodon", "live": True}])
    set_runtime_flag("halt", "ambiguous outcome")

    mastodon = _platform(rail.rail_payload(), "mastodon")
    assert mastodon["signal"] == "red"
    assert mastodon["reason"] == "halted: ambiguous outcome"


def test_publishing_disabled_greys_every_platform(monkeypatch):
    monkeypatch.setenv("PUBLISH_ENABLED", "false")
    payload = rail.rail_payload()
    assert {item["signal"] for item in payload["platforms"]} == {"grey"}


def test_a_locked_platform_still_says_whether_it_is_connected(monkeypatch):
    """0.57.2: "off" for all looked as if the connections were gone."""
    monkeypatch.setenv("PUBLISH_ENABLED", "false")
    state = {"reason": "", "status": sessions.GREEN}
    locked = {
        "halt": None,
        "platform_halt": None,
        "publishable": {"mastodon"},
        "paused": False,
    }
    signal = rail._platform_signal("mastodon", **locked, state=state)
    assert signal == ("grey", "connected, publishing is locked")
    # A platform the operator turned off says so, locked or not.
    off = rail._platform_signal("x", **locked, state=state)
    assert off == ("grey", rail.TURNED_OFF)
    for status in (sessions.UNINITIALIZED, sessions.EXPIRED):
        gone = {**state, "status": status}
        assert rail._platform_signal("mastodon", **locked, state=gone) == (
            "grey",
            "not connected, publishing is locked",
        )


def test_today_counts_posts_in_the_last_day_against_the_cap():
    content_id = _content("mastodon")
    now = datetime.now(UTC)
    for hours in (1, 5, 30):  # the 30 h one is outside the rolling day
        get_pool().execute(
            "INSERT INTO post_history (idea_id, platform, status, content_id, "
            "last_posted_at) SELECT idea_id, platform, 'published', id, ? "
            "FROM contents WHERE id = ?",
            ((now - timedelta(hours=hours)).isoformat(), content_id),
        )
    get_pool().commit()

    mastodon = _platform(rail.rail_payload(), "mastodon")

    assert mastodon["today"] == 2
    assert mastodon["cap"] == settings.sched_platform_caps["mastodon"]


def test_incidents_are_recent_warnings_and_errors_newest_first():
    events.record("settings.reset", setting="timezone")  # info: not an incident
    events.record("publish.failed", platform="mastodon", error="timeout")
    events.record("publish.failed", platform="lens", error="off: not listed")
    events.record("probe.failed", error="browser gone")

    incidents = rail.rail_payload()["incidents"]

    assert [event["kind"] for event in incidents] == ["probe.failed", "publish.failed"]
    assert incidents[0]["summary"] == events.KINDS["probe.failed"].summary


def test_a_rewrite_problem_goes_once_the_variant_is_written():
    def kinds() -> list[str]:
        return [event["kind"] for event in rail.rail_payload()["incidents"]]

    events.record("rewrite.failed", platform="mastodon", idea_id="i1", error="e")
    assert kinds() == ["rewrite.failed"]
    events.record("rewrite.generated", platform="mastodon", idea_id="i2")
    assert kinds() == ["rewrite.failed"]  # another idea's variant
    events.record("rewrite.generated", platform="mastodon", idea_id="i1")
    assert kinds() == []
    events.record("rewrite.rejected", platform="mastodon", idea_id="i1")
    assert kinds() == ["rewrite.rejected"]  # a new problem after the success


def test_alerts_are_the_rules_that_hold_now(monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_SAFE_MODE", "1")

    rules = {alert["rule"] for alert in rail.rail_payload()["alerts"]}

    assert "safe_mode" in rules


def test_activity_is_the_last_five_events():
    for index in range(7):
        events.record("settings.reset", setting=f"s{index}")

    activity = rail.rail_payload()["activity"]

    assert len(activity) == 5
    assert activity[0]["data"]["setting"] == "s6"


def test_safe_mode_is_reported(monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_SAFE_MODE", "1")
    assert rail.rail_payload()["safe_mode"] is True


# --- route ------------------------------------------------------------------------
def test_rail_endpoint_serves_the_payload():
    _beat_at(datetime.now(UTC))
    response = TestClient(app).get("/api/rail")

    assert response.status_code == 200
    body = response.json()
    assert body["scheduler"]["state"] == "running"
    assert body["version"] == __version__
