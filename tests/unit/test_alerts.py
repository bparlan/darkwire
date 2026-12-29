"""P5.5: alert rules hold for conditions that are true now, and clear by themselves.

Rule checks are pure over ``Facts``, so most tests build facts directly;
the last group runs :func:`alerts.gather` on a real database.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import alerts
from autonomedia.cli import main as cli_main
from autonomedia.core import events
from autonomedia.core.database import (
    approve_content,
    get_pool,
    init_db,
    save_content,
    set_idea_kind,
    set_runtime_flag,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.core.status import EXPIRED, GREEN, UNINITIALIZED
from autonomedia.web.app import app

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    init_db()


def _facts(**changes) -> alerts.Facts:
    """Facts where nothing is wrong; each test breaks one thing."""
    healthy = alerts.Facts(
        now=NOW,
        publishable=frozenset({"mastodon", "bluesky"}),
        paused_platforms=frozenset(),
        sessions={
            "mastodon": {"status": GREEN, "reason": "ok"},
            "bluesky": {"status": GREEN, "reason": "ok"},
        },
        halt=None,
        platform_halts={},
        heartbeat={"ts": NOW.isoformat(), "state": "ticked"},
        tick_seconds=60,
        runway={"mastodon": 10.0, "bluesky": 10.0},
        overdue=[],
        pairs=[],
        ready_pairs=frozenset(),
        last_backup_failed=None,
        last_backup_created=None,
        safe_mode=False,
    )
    return replace(healthy, **changes)


def _rules(facts: alerts.Facts) -> list[str]:
    return [alert["rule"] for alert in alerts.evaluate(facts)]


def test_nothing_wrong_means_no_alerts():
    assert alerts.evaluate(_facts()) == []


def test_every_rule_is_registered_once_with_a_known_level_and_view():
    keys = [rule.key for rule in alerts.RULES]
    assert len(keys) == len(set(keys))
    assert set(keys) == {
        "safe_mode",
        "halted",
        "session_expired",
        "scheduler_stale",
        "recurring_overdue",
        "recurring_due_unready",
        "runway_low",
        "backup_failed",
        "backup_overdue",
        "telegram_silent",
    }
    views = {
        "settings",
        "scheduler",
        "platforms",
        "results",
        "review",
        "contents",
        "notes",
    }
    for rule in alerts.RULES:
        assert rule.level in (alerts.WARNING, alerts.ERROR)
        assert rule.view in views


def test_safe_mode():
    assert _rules(_facts(safe_mode=True)) == ["safe_mode"]


def test_global_and_platform_halts():
    found = alerts.evaluate(
        _facts(halt="ambiguous post", platform_halts={"mastodon": "2 fails"})
    )

    assert [(alert["rule"], alert["platform"]) for alert in found] == [
        ("halted", None),
        ("halted", "mastodon"),
    ]
    assert "ambiguous post" in found[0]["title"]


def test_a_platform_that_is_turned_off_raises_no_halt():
    assert alerts.evaluate(_facts(platform_halts={"lens": "2 fails"})) == []


def test_expired_or_missing_session_on_a_publishing_platform():
    facts = _facts(
        sessions={
            "mastodon": {"status": EXPIRED, "reason": "signed out"},
            "bluesky": {"status": UNINITIALIZED, "reason": ""},
            "x": {"status": EXPIRED, "reason": "compose-only: not watched"},
        }
    )

    found = alerts.evaluate(facts)

    assert [(alert["rule"], alert["platform"]) for alert in found] == [
        ("session_expired", "mastodon"),
        ("session_expired", "bluesky"),
    ]
    assert found[0]["detail"] == "signed out"


def test_a_paused_platform_is_not_watched():
    facts = _facts(
        paused_platforms=frozenset({"mastodon"}),
        sessions={"mastodon": {"status": EXPIRED}, "bluesky": {"status": GREEN}},
        runway={"mastodon": 0.0, "bluesky": 10.0},
    )

    assert alerts.evaluate(facts) == []


def test_scheduler_stale_but_not_stopped_or_never_started():
    old = (NOW - timedelta(minutes=30)).isoformat()

    assert _rules(_facts(heartbeat={"ts": old, "state": "ticked"})) == [
        "scheduler_stale"
    ]
    assert _rules(_facts(heartbeat={"ts": old, "state": "stopped"})) == []
    assert _rules(_facts(heartbeat=None)) == []
    fresh = (NOW - timedelta(seconds=90)).isoformat()
    assert _rules(_facts(heartbeat={"ts": fresh, "state": "ticked"})) == []


def test_overdue_recurring_is_one_alert_per_platform():
    overdue = [
        {"idea_id": "a", "topic": "A", "platform": "mastodon", "days_since": None},
        {"idea_id": "b", "topic": "B", "platform": "mastodon", "days_since": 40},
        {"idea_id": "a", "topic": "A", "platform": "x", "days_since": None},
    ]

    found = alerts.evaluate(_facts(overdue=overdue))

    assert [alert["platform"] for alert in found] == ["mastodon"]  # x: compose-only
    assert found[0]["title"] == "mastodon: 2 recurring overdue, 1 never posted"
    assert [item["idea_id"] for item in found[0]["items"]] == ["a", "b"]


def _pair(idea_id: str, due_in_days: float, *, within: bool = True) -> dict:
    return {
        "idea_id": idea_id,
        "topic": idea_id.upper(),
        "platform": "mastodon",
        "due_at": (NOW + timedelta(days=due_in_days)).isoformat(),
        "within": within,
    }


def test_due_soon_without_an_approved_variant():
    pairs = [_pair("soon", 2), _pair("later", 5), _pair("late", -1, within=False)]

    found = alerts.evaluate(_facts(pairs=pairs))

    assert [alert["rule"] for alert in found] == ["recurring_due_unready"]
    assert [item["idea_id"] for item in found[0]["items"]] == ["soon"]


def test_due_soon_clears_with_an_approved_variant():
    facts = _facts(
        pairs=[_pair("soon", 2)], ready_pairs=frozenset({("soon", "mastodon")})
    )

    assert alerts.evaluate(facts) == []


def test_runway_below_seven_days():
    found = alerts.evaluate(_facts(runway={"mastodon": 2.5, "bluesky": None}))

    assert [(alert["rule"], alert["platform"]) for alert in found] == [
        ("runway_low", "mastodon")
    ]
    assert found[0]["runway_days"] == 2.5


def test_backup_failed_until_a_later_backup_succeeds():
    failed = {"ts": NOW.isoformat(), "data": {"error": "disk full"}}
    earlier = {"ts": (NOW - timedelta(days=1)).isoformat(), "data": {}}
    later = {"ts": (NOW + timedelta(minutes=1)).isoformat(), "data": {}}

    found = alerts.evaluate(
        _facts(last_backup_failed=failed, last_backup_created=earlier)
    )
    assert [alert["rule"] for alert in found] == ["backup_failed"]
    assert found[0]["detail"] == "disk full"
    assert (
        alerts.evaluate(_facts(last_backup_failed=failed, last_backup_created=later))
        == []
    )


def test_errors_come_before_warnings():
    found = alerts.evaluate(_facts(safe_mode=True, halt="stop"))

    assert [alert["rule"] for alert in found] == ["halted", "safe_mode"]


def test_a_broken_rule_does_not_hide_the_others(monkeypatch):
    def boom(facts):
        raise RuntimeError("bad data")

    broken = replace(alerts.RULES_BY_KEY["runway_low"], check=boom)
    monkeypatch.setattr(
        alerts,
        "RULES",
        tuple(broken if rule.key == "runway_low" else rule for rule in alerts.RULES),
    )

    found = alerts.evaluate(_facts(safe_mode=True))

    assert [alert["rule"] for alert in found] == [alerts.RULE_FAILED, "safe_mode"]
    assert "runway_low" in found[0]["title"]


# --- gather() on a real database -------------------------------------------


def _recurring_published(days_ago: float) -> str:
    idea_id = store_idea("Ref link", "Base content.", ["mastodon"])
    set_idea_kind(idea_id, RECURRING, 30)
    content_id = save_content(idea_id, "mastodon", "First variant.")["id"]
    approve_content(content_id)
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "last_posted_at) VALUES (?, 'mastodon', 'published', ?, ?)",
        (idea_id, content_id, (NOW - timedelta(days=days_ago)).isoformat()),
    )
    get_pool().commit()
    return idea_id


def _due_unready(now: datetime = NOW) -> list[dict]:
    return [
        alert
        for alert in alerts.evaluate(alerts.gather(now))
        if alert["rule"] == "recurring_due_unready"
    ]


def test_gather_finds_a_recurring_pair_due_soon_then_clears_on_approval():
    idea_id = _recurring_published(days_ago=28)  # gap 30 d: due in 2 d

    found = _due_unready()
    assert [item["idea_id"] for item in found[0]["items"]] == [idea_id]

    fresh = save_content(idea_id, "mastodon", "A fresh rewrite.")["id"]
    approve_content(fresh)
    assert _due_unready() == []


def test_gather_ignores_a_pair_due_later():
    _recurring_published(days_ago=20)  # due in 10 d

    assert _due_unready() == []


def test_gather_reads_backup_events_and_the_heartbeat():
    events.record("backup.failed", error="disk full")
    set_runtime_flag(
        "heartbeat",
        json.dumps({"ts": (NOW - timedelta(hours=1)).isoformat(), "state": "ticked"}),
    )

    facts = alerts.gather(NOW)

    assert facts.last_backup_failed is not None
    assert facts.heartbeat is not None
    rules = _rules(facts)
    assert "backup_failed" in rules
    assert "scheduler_stale" in rules


def test_endpoint_serves_alerts_and_the_registry(monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_SAFE_MODE", "1")

    body = TestClient(app).get("/api/alerts").json()

    assert "safe_mode" in {alert["rule"] for alert in body["alerts"]}
    assert [rule["key"] for rule in body["rules"]] == [r.key for r in alerts.RULES]


def test_cli_exits_one_on_an_error_alert(capsys):
    events.record("backup.failed", error="disk full")

    with pytest.raises(SystemExit) as exit_info:
        cli_main.main(["alerts"])

    assert exit_info.value.code == 1
    assert "Last backup failed" in capsys.readouterr().out


def test_cli_lists_the_rules(capsys):
    cli_main.main(["alerts", "--rules"])

    out = capsys.readouterr().out
    assert all(rule.key in out for rule in alerts.RULES)


def test_a_stale_backup_is_overdue():
    now = _facts().now
    assert _rules(_facts(last_backup_at=now - timedelta(hours=25))) == []
    assert _rules(_facts(last_backup_at=now - timedelta(hours=27))) == [
        "backup_overdue"
    ]
