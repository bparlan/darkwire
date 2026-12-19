"""P5.1: posting windows in the operator's timezone, wake handling, no catch-up.

* Windows are local wall-clock times; one may cross midnight; DST is handled.
* Outside every window the queue waits (a timing reason) until the next one
  opens; a manual publish is the operator's call and ignores windows.
* A scheduler pass gap over twice the tick is a wake: it records
  ``scheduler.woke`` with the windows missed, publishes nothing that pass, and
  makes the next publish re-check its session.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import scheduler
from autonomedia.core import events, sessions, windows
from autonomedia.core.config import registry
from autonomedia.core.config.registry import SettingsError
from autonomedia.core.database import (
    approve_content,
    close_connection,
    init_db,
    runtime_flag,
    save_content,
    set_runtime_flag,
    store_idea,
)
from autonomedia.core.status import GREEN
from autonomedia.web.main import app

DEFAULT = windows.DEFAULT
ATHENS = "Europe/Athens"  # UTC+2 in winter, UTC+3 in summer


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "windows.db"))
    monkeypatch.setenv("POSTING_WINDOWS", DEFAULT)
    init_db()
    registry.save({"timezone": ATHENS})
    try:
        yield
    finally:
        close_connection()


# --- parsing and validation ------------------------------------------------------
def test_windows_parse_to_a_canonical_form():
    assert windows.canonical("9:00-11:00,23:00 – 01:00") == "09:00-11:00, 23:00-01:00"
    assert windows.canonical("any") == "any" == windows.canonical("")
    for bad in ("25:00-11:00", "09:00", "10:00-10:00", "9-11"):
        with pytest.raises(ValueError):
            windows.parse(bad)


def test_the_setting_validates_and_stores_the_canonical_form(db):
    assert registry.validate({"posting_windows": "9:00-11:00"}) == {
        "posting_windows": "09:00-11:00"
    }
    with pytest.raises(SettingsError, match="not a time of day"):
        registry.validate({"posting_windows": "24:00-01:00"})


# --- open or closed --------------------------------------------------------------
@pytest.mark.parametrize(
    ("now", "is_open", "edge"),
    [
        (utc(2026, 12, 17, 7, 30), True, utc(2026, 12, 17, 9, 0)),  # 09:30 local
        (utc(2026, 12, 17, 9, 0), False, utc(2026, 12, 17, 11, 0)),  # 11:00 closes
        (utc(2026, 12, 17, 21, 30), True, utc(2026, 12, 17, 23, 0)),  # 23:30 local
        (utc(2026, 12, 17, 22, 30), True, utc(2026, 12, 17, 23, 0)),  # 00:30, overnight
        (utc(2026, 12, 17, 23, 30), False, utc(2026, 12, 18, 7, 0)),  # 01:30
    ],
)
def test_state_in_local_time_with_an_overnight_window(now, is_open, edge):
    state = windows.state(now, DEFAULT, ATHENS)
    assert state["open"] is is_open
    assert (state["closes_at"] if is_open else state["opens_at"]) == edge


def test_daylight_saving_keeps_the_wall_clock_time():
    winter = windows.state(utc(2026, 1, 10, 6, 0), "09:00-11:00", ATHENS)
    summer = windows.state(utc(2026, 7, 10, 5, 0), "09:00-11:00", ATHENS)
    assert winter["opens_at"] == utc(2026, 1, 10, 7, 0)  # 09:00 at UTC+2
    assert summer["opens_at"] == utc(2026, 7, 10, 6, 0)  # 09:00 at UTC+3


def test_any_is_always_open():
    assert windows.state(utc(2026, 12, 17, 3, 0), "any", ATHENS)["open"] is True


def test_windows_closed_inside_a_gap_are_counted():
    slept, woke = utc(2026, 12, 17, 6, 0), utc(2026, 12, 17, 17, 0)  # 08:00 → 19:00
    # 09-11 and 13-14 closed while asleep; 18-20 is open at wake, not missed.
    assert windows.closed_between(slept, woke, DEFAULT, ATHENS) == 2
    assert windows.closed_between(slept, woke, "any", ATHENS) == 0


# --- the queue -------------------------------------------------------------------
def approved() -> str:
    idea_id = store_idea("Topic", "Base content.", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft body.")["id"]
    approve_content(content_id)
    return content_id


def test_outside_a_window_the_queue_waits_for_the_next_one(db):
    content_id = approved()
    closed = utc(2026, 12, 17, 10, 0)  # 12:00 local, between windows

    view = scheduler.schedule_view(closed, check_session=False)
    (row,) = [r for r in view["rows"] if r["content_id"] == content_id]

    assert row["eligible"] is False
    assert scheduler.WINDOW_REASON in row["blocks"]
    assert row["state"] == "waiting"  # a timing reason, not a blocker
    assert row["next_due"] == utc(2026, 12, 17, 11, 0).isoformat()  # 13:00 local
    assert view["window"]["open"] is False
    assert scheduler.select_next(view) is None


def test_inside_a_window_the_queue_is_free(db):
    content_id = approved()
    view = scheduler.schedule_view(utc(2026, 12, 17, 11, 30), check_session=False)
    (row,) = [r for r in view["rows"] if r["content_id"] == content_id]
    assert scheduler.WINDOW_REASON not in row["blocks"]
    assert view["window"]["closes_at"] == utc(2026, 12, 17, 12, 0).isoformat()


def test_a_manual_publish_is_not_held_to_the_windows(db):
    from autonomedia.publish.preflight import _ignore_manual_blocks

    assert _ignore_manual_blocks(scheduler.WINDOW_REASON)


# --- waking from sleep -----------------------------------------------------------
def test_a_long_gap_is_a_wake_recorded_with_the_missed_windows(db):
    slept, woke = utc(2026, 12, 17, 6, 0), utc(2026, 12, 17, 17, 0)

    assert scheduler.woke_from_sleep(slept, woke) is True

    event = events.latest("scheduler.woke")
    assert event["data"] == {"gap_seconds": 11 * 3600, "windows_missed": 2}
    assert runtime_flag("woke_at") == woke.isoformat()


def test_a_normal_tick_gap_is_not_a_wake(db):
    now = utc(2026, 12, 17, 12, 0)
    assert scheduler.woke_from_sleep(None, now) is False
    assert scheduler.woke_from_sleep(now - timedelta(seconds=90), now) is False
    assert events.latest("scheduler.woke") is None


async def test_the_loop_publishes_nothing_on_the_pass_it_wakes(db, monkeypatch):
    """The first pass after a wake only records it; the publish waits a tick."""
    import asyncio

    passes: list[str] = []
    times = iter([utc(2026, 12, 17, 6, 0), utc(2026, 12, 17, 17, 0)])
    stop = asyncio.Event()

    def clock() -> datetime:
        try:
            return next(times)
        except StopIteration:
            stop.set()
            return utc(2026, 12, 17, 17, 1)

    async def tick(**kwargs):
        passes.append("tick")

    async def no_pause(stop_event, seconds):
        return None

    async def no_sessions(prober):
        return None

    monkeypatch.setattr(scheduler.loop, "_now", clock)
    monkeypatch.setattr(scheduler.loop, "run_tick", tick)
    monkeypatch.setattr(scheduler.loop, "_pause", no_pause)
    monkeypatch.setattr(scheduler.loop, "_check_sessions", no_sessions)

    await scheduler.run_scheduler(mode="dry", stop=stop)

    # Three passes: 06:00 ticks, 17:00 is the wake and does not, 17:01 ticks.
    assert passes == ["tick", "tick"]
    assert events.latest("scheduler.woke") is not None


async def test_a_session_checked_before_the_wake_is_checked_again(db, monkeypatch):
    now = datetime.now(UTC)
    probed: list[list[str]] = []

    def state(platform, now=None):
        return {
            "status": GREEN,
            "verified_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
            "reason": "",
        }

    async def prober(platforms):
        probed.append(list(platforms))
        return {}

    monkeypatch.setattr(sessions, "session_state", state)
    monkeypatch.setattr(sessions, "record_probes", lambda results: None)

    await sessions.ensure_live("mastodon", now=now, prober=prober)
    assert probed == []  # fresh, and no wake since

    set_runtime_flag("woke_at", now.isoformat())
    await sessions.ensure_live("mastodon", now=now, prober=prober)
    assert probed == [["mastodon"]]


# --- surfaces --------------------------------------------------------------------
def test_the_rail_and_schedule_report_the_window(db, capsys, monkeypatch):
    client = TestClient(app)
    window = client.get("/api/rail").json()["window"]
    assert set(window) == {
        "always",
        "open",
        "closes_at",
        "opens_at",
        "windows",
        "timezone",
    }
    assert window["timezone"] == ATHENS and window["windows"] == DEFAULT

    from autonomedia.cli import main as cli_main
    from autonomedia.cli.main import main

    # main() reads the operator's .env into the environment; keep it out.
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    main(["schedule"])
    assert "posting window: " in capsys.readouterr().out
