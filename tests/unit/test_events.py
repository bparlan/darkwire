"""P1.1: the event log replaces ``posting_logs``.

* ``events`` rows carry ``ts, kind, level, platform, idea_id, content_id,
  attempt_id, data``; kinds come from one registry and an unknown kind fails.
* Publish attempts, halts, scheduler decisions, probe verdict changes,
  settings, backups and the process lifecycle each leave an event.
* A publish outcome and its event commit in the same transaction.
"""

from __future__ import annotations

import ast
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from autonomedia import scheduler
from autonomedia.browser.session import write_session
from autonomedia.core import backup, events, migrations
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    clear_halt,
    close_connection,
    finish_publish_attempt,
    get_pool,
    init_db,
    mark_stale_attempts,
    save_content,
    set_runtime_flag,
    store_idea,
)
from autonomedia.core.status import FAILED, NEEDS_AUTH, PUBLISHED
from autonomedia.web.app import app

SRC = Path(__file__).resolve().parents[2] / "src" / "autonomedia"
EMITTERS = {"record", "insert", "latest"}


def _kinds(found: list[dict]) -> list[str]:
    return [event["kind"] for event in found]


def _approved_content(platform: str = "mastodon") -> tuple[str, str]:
    init_db()  # the app migrates on boot; the claim index comes from it
    idea_id = store_idea("topic", "Base content.", [platform])
    content_id = save_content(idea_id, platform, "Draft body.")["id"]
    approve_content(content_id)
    return idea_id, content_id


# --- registry ------------------------------------------------------------------
def test_every_kind_has_a_level_and_a_dotted_name():
    for name, kind in events.KINDS.items():
        assert kind.name == name
        assert kind.level in events.LEVELS
        assert kind.summary
        area, _, verb = name.partition(".")
        assert area.isidentifier() and verb.isidentifier(), name


def test_every_publish_outcome_maps_to_a_registered_kind():
    for kind in events.PUBLISH_OUTCOME_KINDS.values():
        assert kind in events.KINDS


def test_an_unknown_kind_is_refused_and_writes_nothing():
    init_db()
    with pytest.raises(events.UnknownEventKind):
        events.record("publish.teleported")
    assert (
        get_pool()
        .execute("SELECT COUNT(*) FROM events WHERE kind = 'publish.teleported'")
        .fetchone()[0]
        == 0
    )


def test_source_code_names_only_registered_kinds():
    """Every literal kind passed to the event API must be in ``KINDS``."""
    unknown: list[str] = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name not in EMITTERS:
                continue
            for arg in node.args[:2]:
                if (
                    isinstance(arg, ast.Constant)
                    and isinstance(arg.value, str)
                    and "." in arg.value
                    and arg.value.split(".")[0]
                    in {k.split(".")[0] for k in events.KINDS}
                    and arg.value not in events.KINDS
                ):
                    unknown.append(f"{path.relative_to(SRC)}:{node.lineno} {arg.value}")
    assert unknown == []


# --- table and queries -----------------------------------------------------------
def test_record_and_read_back_newest_first_with_filters():
    events.record("probe.changed", platform="bluesky", live=True)
    events.record("probe.changed", platform="mastodon", live=False)
    events.record("settings.reset", setting="timezone")

    assert _kinds(events.recent(3)) == [
        "settings.reset",
        "probe.changed",
        "probe.changed",
    ]
    mastodon = events.recent(platform="mastodon")
    assert len(mastodon) == 1
    assert mastodon[0]["data"] == {"live": False}
    assert mastodon[0]["level"] == "info"
    assert _kinds(events.recent(kinds=["settings.reset"])) == ["settings.reset"]
    future = datetime.now(UTC) + timedelta(minutes=1)
    assert events.recent(since=future) == []
    assert events.latest("probe.changed", platform="bluesky")["data"]["live"] is True


def test_migration_v2_replaces_posting_logs_and_keeps_any_rows():
    init_db()
    conn = get_pool()
    conn.execute("DROP TABLE events")
    conn.execute(
        "CREATE TABLE posting_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "idea_id TEXT, platform TEXT NOT NULL, status TEXT NOT NULL "
        "DEFAULT 'pending', screenshot_path TEXT, error_log TEXT, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.execute(
        "INSERT INTO posting_logs (idea_id, platform, status) "
        "VALUES ('i1', 'x', 'posted')"
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()

    # Later migrations see their columns already there and change nothing.
    assert migrations.migrate(conn) == list(range(2, migrations.LATEST + 1))

    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "posting_logs" not in tables
    migrated = events.latest("schema.migrated")
    assert migrated is not None
    assert migrated["data"]["version"] == 2
    assert migrated["data"]["posting_logs"][0]["platform"] == "x"


# --- publish path ------------------------------------------------------------------
def test_claim_and_outcome_are_recorded_with_their_ids():
    idea_id, content_id = _approved_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(
        attempt_id, content_id, PUBLISHED, url="https://example.test/1"
    )

    published, claimed = events.recent(kinds=["publish.claimed", "publish.published"])
    assert claimed["kind"] == "publish.claimed"
    assert published["kind"] == "publish.published"
    for event in (claimed, published):
        assert event["attempt_id"] == attempt_id
        assert event["content_id"] == content_id
        assert event["idea_id"] == idea_id
        assert event["platform"] == "mastodon"
    assert published["data"]["url"] == "https://example.test/1"


def test_a_lost_claim_records_nothing():
    _idea_id, content_id = _approved_content()
    assert claim_content_for_publish(content_id) is not None
    assert claim_content_for_publish(content_id) is None  # still in flight
    assert len(events.recent(kinds=["publish.claimed"])) == 1


def test_signed_out_outcome_records_the_outcome_and_the_halt():
    _idea_id, content_id = _approved_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, NEEDS_AUTH, error="signed out")

    assert _kinds(events.recent(2)) == ["scheduler.halted", "publish.needs_auth"]
    assert events.latest("scheduler.halted")["data"]["reason"] == "signed out"


def test_a_transient_failure_does_not_halt():
    _idea_id, content_id = _approved_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, FAILED, error="timeout")

    assert events.latest("publish.failed")["data"]["error"] == "timeout"
    assert events.latest("scheduler.halted") is None


def test_an_interrupted_attempt_is_recorded_and_halts():
    _idea_id, content_id = _approved_content()
    attempt_id = claim_content_for_publish(content_id)
    get_pool().execute(
        "UPDATE post_history SET created_at = datetime('now', '-1 hour') WHERE id = ?",
        (attempt_id,),
    )
    get_pool().commit()

    assert mark_stale_attempts() == 1

    interrupted = events.latest("publish.interrupted")
    assert interrupted is not None
    assert interrupted["attempt_id"] == attempt_id
    assert interrupted["content_id"] == content_id
    assert events.latest("scheduler.halted") is not None


def test_every_interrupted_attempt_gets_its_own_event():
    attempts = []
    for _ in range(2):
        _idea_id, content_id = _approved_content()
        attempts.append(claim_content_for_publish(content_id))
    get_pool().execute(
        "UPDATE post_history SET created_at = datetime('now', '-1 hour')"
    )
    get_pool().commit()

    assert mark_stale_attempts() == 2

    recorded = {e["attempt_id"] for e in events.recent(kinds=["publish.interrupted"])}
    assert recorded == set(attempts)


def test_writes_on_an_unmigrated_database_migrate_it_first():
    """A CLI command may write before anything called ``init_db``."""
    init_db()
    conn = get_pool()
    conn.execute("DROP TABLE events")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    close_connection()

    set_runtime_flag("halt", "from the CLI")  # opens through get_pool only

    assert get_pool().execute("PRAGMA user_version").fetchone()[0] == migrations.LATEST
    assert events.latest("scheduler.halted")["data"]["reason"] == "from the CLI"


def test_halt_and_resume_are_recorded_once_each():
    set_runtime_flag("halt", "operator stop")
    clear_halt()
    clear_halt()  # nothing to clear: no second event

    assert _kinds(events.recent(kinds=["scheduler.resumed", "scheduler.halted"])) == [
        "scheduler.resumed",
        "scheduler.halted",
    ]


# --- scheduler and probes -----------------------------------------------------------
def test_repeated_decisions_are_recorded_once():
    assert events.record_decision("c1", "x", mode="dry", action="would_publish")
    assert events.record_decision("c1", "x", mode="dry", action="would_publish") is None
    assert events.record_decision("c1", "x", mode="live", action="publish")
    assert events.record_decision("c2", "x", mode="live", action="publish")
    assert len(events.recent(kinds=["scheduler.decision"])) == 3


def test_every_publish_decision_is_recorded_even_a_retry():
    assert events.record_decision("c1", "x", mode="live", action="publish")
    assert events.record_decision("c1", "x", mode="live", action="publish")
    assert len(events.recent(kinds=["scheduler.decision"])) == 2


async def test_a_dry_tick_records_what_it_would_publish(monkeypatch):
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    _idea_id, content_id = _approved_content()
    old = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    get_pool().execute(
        "UPDATE contents SET approved_at = ? WHERE id = ?", (old, content_id)
    )
    get_pool().commit()

    selected = await scheduler.run_tick(mode="dry")

    assert selected is not None
    decision = events.latest("scheduler.decision")
    assert decision is not None
    assert decision["content_id"] == content_id
    assert decision["data"]["action"] == "would_publish"


def test_probe_verdicts_are_recorded_only_when_they_change():
    first = [
        {"platform": "x", "live": True, "reason": "ok"},
        {"platform": "bluesky", "live": False, "reason": "signed out"},
    ]
    assert len(events.record_probe_results(first)) == 2
    assert events.record_probe_results(first) == []
    changed = [{"platform": "x", "live": False, "reason": "expired"}]
    assert len(events.record_probe_results(changed)) == 1
    assert events.latest("probe.changed", platform="x")["data"] == {
        "live": False,
        "was": True,
        "reason": "expired",
    }


def _due_session(platform: str, tmp_path, monkeypatch) -> None:
    """A connected platform whose last verification is old enough to re-check."""
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    write_session(
        settings.profile_dir(platform),
        "@me",
        now=datetime.now(UTC) - timedelta(hours=20),
    )


async def test_a_crashing_session_check_is_recorded(tmp_path, monkeypatch):
    _due_session("x", tmp_path, monkeypatch)
    stop = asyncio.Event()

    async def broken_prober(_platforms):
        stop.set()
        raise RuntimeError("browser gone")

    monkeypatch.setattr(scheduler.loop, "_pause", _no_pause)
    loop = scheduler.run_scheduler(mode="dry", prober=broken_prober, stop=stop)
    await asyncio.wait_for(loop, 2)

    failed = events.latest("probe.failed")
    assert failed is not None
    assert "browser gone" in failed["data"]["error"]


async def test_session_check_verdicts_feed_the_event_log(tmp_path, monkeypatch):
    _due_session("x", tmp_path, monkeypatch)
    stop = asyncio.Event()

    async def prober(platforms):
        stop.set()
        return [{"platform": p, "live": True, "reason": "ok"} for p in platforms]

    monkeypatch.setattr(scheduler.loop, "_pause", _no_pause)
    loop = scheduler.run_scheduler(mode="dry", prober=prober, stop=stop)
    await asyncio.wait_for(loop, 2)

    assert events.latest("probe.changed", platform="x")["data"]["live"] is True


async def test_a_failing_session_check_does_not_stop_the_tick(tmp_path, monkeypatch):
    _due_session("x", tmp_path, monkeypatch)
    stop = asyncio.Event()
    ticks: list[str] = []

    async def broken_prober(_platforms):
        raise RuntimeError("browser gone")

    async def tick(**kwargs):
        ticks.append(kwargs["mode"])
        stop.set()

    monkeypatch.setattr(scheduler.loop, "run_tick", tick)
    monkeypatch.setattr(scheduler.loop, "_pause", _no_pause)
    loop = scheduler.run_scheduler(mode="live", prober=broken_prober, stop=stop)
    await asyncio.wait_for(loop, 2)

    assert ticks == ["live"]


async def test_a_crashed_tick_is_recorded_and_the_loop_goes_on(monkeypatch):
    init_db()
    stop = asyncio.Event()
    ticks = 0

    async def tick(**_kwargs):
        nonlocal ticks
        ticks += 1
        if ticks == 2:
            stop.set()
        raise RuntimeError("tick blew up")

    async def no_probe(_platforms):
        return []

    monkeypatch.setattr(scheduler.loop, "run_tick", tick)
    monkeypatch.setattr(scheduler.loop, "_pause", _no_pause)
    loop = scheduler.run_scheduler(mode="dry", prober=no_probe, stop=stop)
    await asyncio.wait_for(loop, 2)

    assert ticks == 2
    failed = events.recent(kinds=["scheduler.tick_failed"])
    assert len(failed) == 2
    assert failed[0]["level"] == "error"
    assert failed[0]["data"] == {"mode": "dry", "error": "RuntimeError: tick blew up"}


async def test_a_check_failure_that_cannot_be_recorded_keeps_the_loop(
    tmp_path, monkeypatch
):
    _due_session("x", tmp_path, monkeypatch)
    stop = asyncio.Event()
    calls = 0

    async def broken_prober(_platforms):
        nonlocal calls
        calls += 1
        if calls == 2:
            stop.set()
        raise RuntimeError("browser gone")

    def broken_record(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(events, "record", broken_record)
    monkeypatch.setattr(scheduler.loop, "_pause", _no_pause)
    loop = scheduler.run_scheduler(mode="dry", prober=broken_prober, stop=stop)
    await asyncio.wait_for(loop, 2)

    assert calls == 2


async def _no_pause(_stop, _seconds) -> None:
    return None


def test_standalone_scheduler_records_an_interrupted_stop(monkeypatch):
    def interrupted(coro):
        coro.close()
        raise KeyboardInterrupt

    monkeypatch.setattr(scheduler.loop.asyncio, "run", interrupted)

    with pytest.raises(KeyboardInterrupt):
        scheduler.run_standalone(mode="off")

    stopped = events.latest("app.stopped")
    assert stopped is not None
    assert stopped["data"] == {"role": "scheduler", "clean": False}


# --- settings, backups, lifecycle ---------------------------------------------
def test_settings_changes_and_resets_are_recorded():
    registry.save({"sched_min_gap_minutes": 45})
    registry.reset("sched_min_gap_minutes")

    reset, changed = events.recent(kinds=["settings.changed", "settings.reset"])
    assert changed["data"]["setting"] == "sched_min_gap_minutes"
    assert changed["data"]["new"] == 45
    assert reset["data"]["setting"] == "sched_min_gap_minutes"


async def test_the_daily_backup_is_recorded():
    init_db()
    stop = asyncio.Event()
    task = asyncio.create_task(backup.run_maintenance(stop, interval=0.01))
    for _ in range(200):
        if events.latest("backup.created"):
            break
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, 2)

    created = events.latest("backup.created")
    assert created is not None
    assert created["data"]["reason"] == "daily"


def test_a_restore_is_recorded_in_the_restored_database():
    store_idea("Kept", "body", ["x"])
    source = backup.create("manual")
    backup.restore(source)

    restored = events.latest("backup.restored")
    assert restored is not None
    assert restored["data"]["source"] == str(source)


def test_the_runtime_records_start_and_stop(monkeypatch):
    async def fake_loop(*, stop: asyncio.Event, **_kwargs) -> None:
        await stop.wait()

    monkeypatch.setattr(scheduler.loop, "run_scheduler", fake_loop)
    app.state.run_scheduler = True
    try:
        with TestClient(app):
            assert events.latest("app.started") is not None
    finally:
        app.state.run_scheduler = False
    close_connection()  # read through a fresh connection, as the next start would

    stopped = events.latest("app.stopped")
    assert stopped is not None
    assert stopped["data"]["role"] == "app"
