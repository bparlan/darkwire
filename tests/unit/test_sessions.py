"""P2.1: one session truth for the queue, the Platforms page, compose and publish.

* ``session_state`` takes the newest verification (connect or a definite
  probe) and answers green / stale / expired / uninitialized.
* Probe verdicts are stored on ``connections``; an unclear probe changes nothing.
* The maintenance job re-checks a platform once half the max age has passed;
  a publish checks first unless the platform was verified in the last hour.
* Every reader agrees: schedule view, rail, connections roster, preflight.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import rail, scheduler
from autonomedia.browser.provider import profile_lock
from autonomedia.browser.session import write_session
from autonomedia.core import events, sessions
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    approve_content,
    get_connection,
    init_db,
    save_content,
    store_idea,
    upsert_connection,
)
from autonomedia.publish import run as publish_mod
from autonomedia.web.app import app

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    init_db()


def _connect(platform: str, at: datetime) -> None:
    write_session(settings.profile_dir(platform), "@me", now=at)


def _probed(platform: str, live: bool, at: datetime) -> None:
    sessions.record_probes(
        [
            {
                "platform": platform,
                "live": live,
                "reason": "ok" if live else "signed out",
                "checked_at": at.isoformat(),
                "profile_path": str(settings.profile_dir(platform)),
            }
        ]
    )


class FakeProber:
    def __init__(self, verdicts: dict[str, bool | None]):
        self.verdicts = verdicts
        self.calls: list[list[str]] = []

    async def __call__(self, platforms: list[str]) -> list[dict]:
        self.calls.append(list(platforms))
        return [
            {
                "platform": p,
                "live": self.verdicts.get(p),
                "reason": "fake",
                "checked_at": datetime.now(UTC).isoformat(),
                "profile_path": str(settings.profile_dir(p)),
            }
            for p in platforms
        ]


# --- the state ------------------------------------------------------------------------
def test_no_session_file_is_uninitialized():
    state = sessions.session_state("mastodon", now=NOW)
    assert state["status"] == "uninitialized"
    assert state["reason"] == "not connected"


def test_a_fresh_connect_is_green_and_ages_into_stale():
    _connect("mastodon", NOW - timedelta(hours=3))
    green = sessions.session_state("mastodon", now=NOW)
    assert (green["status"], green["source"], green["age_hours"]) == (
        "green",
        "connect",
        3.0,
    )

    stale = sessions.session_state("mastodon", now=NOW + timedelta(hours=30))
    assert stale["status"] == "stale"
    assert stale["reason"] == "not verified for 33 h"


def test_a_successful_probe_renews_an_old_connect():
    _connect("mastodon", NOW - timedelta(days=5))
    _probed("mastodon", True, NOW - timedelta(hours=1))

    state = sessions.session_state("mastodon", now=NOW)

    assert state["status"] == "green"
    assert state["source"] == "probe"


def test_a_refused_probe_wins_until_the_operator_reconnects():
    _connect("mastodon", NOW - timedelta(hours=2))
    _probed("mastodon", False, NOW - timedelta(hours=1))
    assert sessions.session_state("mastodon", now=NOW)["status"] == "expired"

    _connect("mastodon", NOW)  # reconnect is a newer verification
    assert sessions.session_state("mastodon", now=NOW)["status"] == "green"


def test_an_unclear_probe_changes_nothing():
    _connect("mastodon", NOW - timedelta(hours=2))
    sessions.record_probes([{"platform": "mastodon", "live": None, "reason": "?"}])

    state = sessions.session_state("mastodon", now=NOW)

    assert (state["status"], state["source"]) == ("green", "connect")


def test_the_seeded_connection_row_is_not_a_verification():
    _connect("mastodon", NOW - timedelta(days=3))
    upsert_connection("mastodon", str(settings.profile_dir("mastodon")), "green", None)
    assert sessions.session_state("mastodon", now=NOW)["status"] == "stale"


def test_a_relative_recorded_path_resolves_from_the_project_not_the_cwd(
    tmp_path, monkeypatch
):
    """Old rows store ``runtime/browser_profiles/<p>``; launchd starts in ``/``."""
    monkeypatch.setattr(sessions, "project_path", lambda value: tmp_path / value)
    write_session(tmp_path / "runtime/browser_profiles/mastodon", "@me", now=NOW)
    upsert_connection("mastodon", "runtime/browser_profiles/mastodon", "green", None)
    monkeypatch.chdir("/")

    state = sessions.session_state("mastodon", now=NOW)

    assert state["status"] == "green"
    assert state["profile_path"] == str(tmp_path / "runtime/browser_profiles/mastodon")


def test_max_age_is_an_operator_setting():
    registry.save({"session_max_age_hours": 72})
    _connect("mastodon", NOW - timedelta(hours=48))
    assert sessions.session_state("mastodon", now=NOW)["status"] == "green"


# --- probe job and pre-publish check --------------------------------------------------
async def test_the_job_checks_only_platforms_past_half_their_age():
    _connect("mastodon", NOW - timedelta(hours=13))  # due (half of 24 h)
    _connect("bluesky", NOW - timedelta(hours=2))  # fresh
    _connect("x", NOW - timedelta(hours=40))  # stale: due
    prober = FakeProber({"mastodon": True, "x": False})

    await sessions.run_probe_job(now=NOW, prober=prober)

    assert sorted(prober.calls[0]) == ["mastodon", "x"]
    assert get_connection("mastodon")["status"] == "green"
    assert sessions.session_state("x")["status"] == "expired"
    assert events.latest("probe.changed", platform="x")["data"]["live"] is False


async def test_the_job_skips_unconnected_and_refused_platforms():
    _connect("mastodon", NOW - timedelta(hours=20))
    _probed("mastodon", False, NOW - timedelta(hours=13))
    prober = FakeProber({})

    assert await sessions.run_probe_job(now=NOW, prober=prober) == []
    assert prober.calls == []


async def test_publish_checks_first_unless_verified_within_the_hour():
    _connect("mastodon", datetime.now(UTC) - timedelta(minutes=20))
    prober = FakeProber({"mastodon": True})
    assert (await sessions.ensure_live("mastodon", prober=prober))["status"] == "green"
    assert prober.calls == []

    _connect("mastodon", datetime.now(UTC) - timedelta(hours=5))
    state = await sessions.ensure_live("mastodon", prober=prober)
    assert prober.calls == [["mastodon"]]
    assert (state["status"], state["source"]) == ("green", "probe")


async def test_run_publish_stops_before_claiming_when_the_check_refuses(monkeypatch):
    idea_id = store_idea("Topic", "Body", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft body.")["id"]
    approve_content(content_id)
    _connect("mastodon", datetime.now(UTC) - timedelta(hours=5))
    prober = FakeProber({"mastodon": False})
    monkeypatch.setattr(sessions, "_default_prober", prober)

    result = await publish_mod.run_publish(content_id)

    assert result["outcome"] == "rejected"
    assert "refused" in result["error"]
    assert events.latest("publish.claimed") is None  # nothing claimed, no halt
    assert events.latest("scheduler.halted") is None


async def test_browsers_on_one_profile_take_turns():
    order: list[str] = []
    path = settings.profile_dir("mastodon")

    async def use(name: str) -> None:
        async with profile_lock(path):
            order.append(f"{name}-in")
            await asyncio.sleep(0.01)
            order.append(f"{name}-out")

    await asyncio.gather(use("probe"), use("publish"))

    assert order in (
        ["probe-in", "probe-out", "publish-in", "publish-out"],
        ["publish-in", "publish-out", "probe-in", "probe-out"],
    )


# --- every reader agrees --------------------------------------------------------------
def _approved_due(platform: str) -> str:
    idea_id = store_idea("Topic", "Body", [platform])
    content_id = save_content(idea_id, platform, "Draft body.")["id"]
    approve_content(content_id)
    return content_id


def _row(view: dict, content_id: str) -> dict:
    return next(row for row in view["rows"] if row["content_id"] == content_id)


def test_queue_blocks_unconnected_and_refused_but_not_stale():
    stale = _approved_due("mastodon")
    _connect("mastodon", datetime.now(UTC) - timedelta(days=3))
    refused = _approved_due("bluesky")
    _connect("bluesky", datetime.now(UTC) - timedelta(hours=3))
    _probed("bluesky", False, datetime.now(UTC) - timedelta(hours=1))
    missing = _approved_due("x")

    view = scheduler.schedule_view()

    assert "session is not connected" not in _row(view, stale)["blocks"]
    assert "session refused; reconnect the platform" in _row(view, refused)["blocks"]
    assert "session is not connected" in _row(view, missing)["blocks"]


def test_rail_and_roster_read_the_same_state():
    _connect("mastodon", datetime.now(UTC) - timedelta(days=3))
    _connect("bluesky", datetime.now(UTC) - timedelta(hours=1))

    payload = rail.rail_payload()
    signals = {p["platform"]: p for p in payload["platforms"]}
    assert signals["mastodon"]["signal"] == "amber"
    assert signals["mastodon"]["reason"].startswith("not verified for")
    assert signals["bluesky"]["signal"] == "green"

    roster = {
        row["platform"]: row for row in TestClient(app).get("/api/connections").json()
    }
    assert roster["mastodon"]["status"] == "stale"
    assert roster["bluesky"]["status"] == "green"
    assert roster["mastodon"]["state_reason"].startswith("not verified for")


def test_refresh_checks_the_platform_and_stores_the_verdict(monkeypatch):
    _connect("mastodon", datetime.now(UTC) - timedelta(days=3))
    prober = FakeProber({"mastodon": True})
    monkeypatch.setattr(sessions, "_default_prober", prober)

    row = TestClient(app).post("/api/connections/mastodon/refresh").json()

    assert prober.calls == [["mastodon"]]
    assert row["status"] == "green"
    assert row["state_source"] == "probe"


def test_profile_locks_go_with_their_event_loop():
    """Audit C7: the lock map does not keep a finished loop (or its locks)."""
    import gc
    import weakref

    from autonomedia.browser import provider

    path = settings.profile_dir("mastodon")

    async def twice() -> bool:
        return profile_lock(path) is profile_lock(path)

    loop = asyncio.new_event_loop()
    try:
        assert loop.run_until_complete(twice())
        assert loop in provider._profile_locks
    finally:
        loop.close()
    gone = weakref.ref(loop)
    del loop
    gc.collect()
    assert gone() is None
