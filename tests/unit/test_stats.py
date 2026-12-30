"""P1.5: stats from post history and the event log.

* Posts per platform per local day, from ``post_history`` (it predates events).
* Publish outcomes, click-to-proof time and probe failures, from ``events``.
* Queue depth, fresh runway (approved, never published, at the real pace) and
  recurring compliance (recurring ideas must reach each
  targeted platform at least once in 30 days).
* The same numbers feed the CLI, ``GET /api/stats`` and the rail's counts.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import rail, stats
from autonomedia.cli import main as cli_main
from autonomedia.core import events
from autonomedia.core.config import CONNECTABLE_PLATFORMS, registry, settings
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    finish_publish_attempt,
    get_pool,
    init_db,
    save_content,
    set_idea_kind,
    store_idea,
)
from autonomedia.core.idea_kind import ONE_SHOT, RECURRING, kind_for_type
from autonomedia.core.status import FAILED, NEEDS_REVIEW, PUBLISHED
from autonomedia.web.app import app

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _db(monkeypatch):
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    init_db()


def _idea(platforms: list[str], kind: str = "idea", topic: str = "Topic") -> str:
    """``kind`` is the exporter type; its starting idea kind follows it."""
    idea_id = store_idea(topic, "Base content.", platforms, kind=kind_for_type(kind))
    get_pool().execute("UPDATE ideas SET type = ? WHERE id = ?", (kind, idea_id))
    get_pool().commit()
    return idea_id


def _approved(idea_id: str, platform: str) -> str:
    content_id = save_content(idea_id, platform, f"Draft for {platform}.")["id"]
    approve_content(content_id)
    return content_id


def _published(content_id: str, at: datetime) -> None:
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "last_posted_at) SELECT idea_id, platform, 'published', id, ? "
        "FROM contents WHERE id = ?",
        (at.isoformat(), content_id),
    )
    get_pool().commit()


def _platform(payload: dict, name: str) -> dict:
    return next(row for row in payload["platforms"] if row["platform"] == name)


# --- posts per day --------------------------------------------------------------------
def test_posts_per_day_are_counted_on_local_dates():
    registry.save({"timezone": "Europe/Istanbul"})  # UTC+3
    content_id = _approved(_idea(["mastodon"]), "mastodon")
    _published(content_id, datetime(2026, 12, 15, 22, 30, tzinfo=UTC))  # 16th local
    _published(content_id, datetime(2026, 12, 16, 9, 0, tzinfo=UTC))
    _published(content_id, datetime(2026, 12, 14, 9, 0, tzinfo=UTC))

    payload = stats.collect(days=3, now=NOW)

    assert payload["daily"]["dates"] == ["2026-12-14", "2026-12-15", "2026-12-16"]
    assert payload["daily"]["rows"]["mastodon"] == [1, 0, 2]
    assert _platform(payload, "mastodon")["posts"] == 3


def test_posts_outside_the_window_are_left_out():
    content_id = _approved(_idea(["bluesky"]), "bluesky")
    _published(content_id, NOW - timedelta(days=40))

    payload = stats.collect(days=30, now=NOW)

    assert _platform(payload, "bluesky")["posts"] == 0
    assert len(payload["daily"]["dates"]) == 30


# --- outcomes from events -------------------------------------------------------------
def test_outcomes_and_click_to_proof_come_from_the_event_log():
    idea_id = _idea(["mastodon"])
    first = _approved(idea_id, "mastodon")
    attempt = claim_content_for_publish(first)
    finish_publish_attempt(attempt, first, PUBLISHED, url="https://m.test/1")
    # A published draft is claimed again only as a deliberate repost (A3).
    second = claim_content_for_publish(first, repost=True)
    finish_publish_attempt(second, first, FAILED, error="timeout")
    third = claim_content_for_publish(first, repost=True)
    finish_publish_attempt(third, first, NEEDS_REVIEW, error="no proof")

    row = _platform(stats.collect(days=7), "mastodon")

    assert row["attempts"] == 3
    assert row["outcomes"] == {
        "published": 1,
        "failed": 1,
        "needs_auth": 0,
        "needs_review": 1,
        "interrupted": 0,
    }
    assert row["ambiguous"] == 1
    assert row["success_rate"] == pytest.approx(1 / 3, abs=0.01)
    assert row["proof_seconds"]["count"] == 1
    assert row["proof_seconds"]["median"] >= 0


def test_probe_failures_count_refusals_per_platform():
    events.record("probe.changed", platform="bluesky", live=False, reason="signed out")
    events.record("probe.changed", platform="bluesky", live=True)
    events.record("probe.changed", platform="bluesky", live=False, reason="expired")
    events.record("probe.failed", error="browser gone")

    payload = stats.collect(days=7)

    assert _platform(payload, "bluesky")["probe_refusals"] == 2
    assert payload["totals"]["probe_crashes"] == 1


# --- queue, runway, recurring ---------------------------------------------------------
def test_queue_and_fresh_runway_per_platform(monkeypatch):
    monkeypatch.setenv("SCHED_PLATFORM_CAPS", '{"mastodon": 2}')
    idea_id = _idea(["mastodon"])
    used = _approved(idea_id, "mastodon")
    _published(used, NOW - timedelta(days=1))
    for index in range(4):
        _approved(_idea(["mastodon"], topic=f"T{index}"), "mastodon")

    row = _platform(stats.collect(days=7, now=NOW), "mastodon")

    assert row["queue"] == 5
    assert row["fresh"] == 4
    assert row["cap"] == 2
    assert row["runway_days"] == 2.0


def test_the_runway_of_recurring_ideas_follows_their_pace(monkeypatch):
    """M47: four ideas once in 28 days last 28 days, not four posts at the cap."""
    monkeypatch.setenv("SCHED_PLATFORM_CAPS", '{"mastodon": 4}')
    for index in range(4):
        idea_id = _idea(["mastodon"], kind="RefLink", topic=f"T{index}")
        _approved(idea_id, "mastodon")
    get_pool().execute("UPDATE ideas SET cooldown_hours = 672, max_gap_days = 45")
    get_pool().commit()

    row = _platform(stats.collect(now=NOW), "mastodon")

    assert row["fresh"] == 4
    assert row["runway_days"] == 28.0


@pytest.mark.parametrize(
    ("fresh", "recurring", "need", "cap", "days"),
    [
        (4, 0, 0.0, 2, 2.0),  # one-shot texts only: the cap is the pace
        (4, 4, 0.25, 4, 16.0),  # recurring: their own pace
        (4, 4, 9.0, 2, 2.0),  # more asked than allowed: the cap
        (0, 0, 0.25, 4, 0.0),  # everything posted
        (30, 1, 0.5, 2, 15.0),  # many one-shot texts outlast the recurring one
        (4, 4, 0.25, 0, None),
    ],
)
def test_runway_days(fresh, recurring, need, cap, days):
    assert stats.runway_days(fresh, recurring, need, cap) == days


def test_runway_is_unknown_without_a_cap(monkeypatch):
    monkeypatch.setenv("SCHED_PLATFORM_CAPS", '{"mastodon": 0}')
    _approved(_idea(["mastodon"]), "mastodon")
    assert _platform(stats.collect(now=NOW), "mastodon")["runway_days"] is None


def test_recurring_ideas_must_reach_each_target_within_30_days():
    fresh = _idea(["mastodon", "bluesky"], kind="RefLink", topic="Fresh ref")
    stale = _idea(["mastodon"], kind="SelfPromotion", topic="Old promo")
    _idea(["mastodon"], kind="idea", topic="One-off")  # not recurring: ignored
    _published(_approved(fresh, "mastodon"), NOW - timedelta(days=3))
    _published(_approved(stale, "mastodon"), NOW - timedelta(days=45))

    payload = stats.collect(now=NOW)
    recurring = payload["recurring"]

    overdue = {(row["topic"], row["platform"]) for row in recurring["overdue"]}
    assert overdue == {("Fresh ref", "bluesky"), ("Old promo", "mastodon")}
    old = next(row for row in recurring["overdue"] if row["topic"] == "Old promo")
    assert old["days_since"] == 45
    never = next(row for row in recurring["overdue"] if row["platform"] == "bluesky")
    assert never["days_since"] is None
    mastodon = _platform(payload, "mastodon")["recurring"]
    assert mastodon == {"targets": 2, "within": 1, "compliance_pct": 50}


def test_the_stored_kind_decides_not_the_exporter_type():
    made_one_shot = _idea(["mastodon"], kind="RefLink", topic="Now one-shot")
    set_idea_kind(made_one_shot, ONE_SHOT)
    made_recurring = _idea(["mastodon"], kind="idea", topic="Now recurring")
    set_idea_kind(made_recurring, RECURRING)

    overdue = {row["topic"] for row in stats.collect(now=NOW)["recurring"]["overdue"]}

    assert overdue == {"Now recurring"}


def test_an_idea_with_its_own_gap_is_measured_against_it():
    weekly = _idea(["mastodon"], kind="RefLink", topic="Weekly")
    set_idea_kind(weekly, RECURRING, max_gap_days=7)
    monthly = _idea(["mastodon"], kind="RefLink", topic="Monthly")
    _published(_approved(weekly, "mastodon"), NOW - timedelta(days=10))
    _published(_approved(monthly, "mastodon"), NOW - timedelta(days=10))

    recurring = stats.collect(now=NOW)["recurring"]

    assert [(r["topic"], r["gap_days"]) for r in recurring["overdue"]] == [
        ("Weekly", 7.0)
    ]
    assert recurring["window_days"] == settings.recurring_max_gap_days == 30


def test_a_paused_recurring_idea_is_not_overdue():
    idea_id = _idea(["mastodon"], kind="RefLink")
    get_pool().execute(
        "UPDATE ideas SET paused_at = CURRENT_TIMESTAMP WHERE id = ?", (idea_id,)
    )
    get_pool().commit()
    assert stats.collect(now=NOW)["recurring"]["overdue"] == []


# --- surfaces -------------------------------------------------------------------------
def test_every_connectable_platform_has_a_row():
    payload = stats.collect()
    assert [row["platform"] for row in payload["platforms"]] == list(
        CONNECTABLE_PLATFORMS
    )
    assert payload["timezone"] == settings.timezone


def test_the_rail_counts_overdue_and_runway_from_the_same_numbers(monkeypatch):
    monkeypatch.setenv("SCHED_PLATFORM_CAPS", '{"mastodon": 2, "bluesky": 1}')
    idea_id = _idea(["mastodon", "linkedin"], kind="RefLink")
    _approved(idea_id, "mastodon")
    _approved(_idea(["bluesky"]), "bluesky")
    assert rail.rail_payload()["counts"]["recurring_overdue"] == 0  # M47: planned
    get_pool().execute("UPDATE contents SET approved_at = datetime('now', '-40 days')")
    get_pool().commit()

    counts = rail.rail_payload()["counts"]

    # linkedin is compose-only: its overdue target is not an operator alert.
    assert counts["recurring_overdue"] == 1
    assert counts["runway_days"] == 1.0  # bluesky, the shortest publishable runway


def test_stats_endpoint_validates_days():
    client = TestClient(app)
    assert client.get("/api/stats?days=7").json()["days"] == 7
    assert client.get("/api/stats?days=0").status_code == 422
    assert client.get("/api/stats?days=400").status_code == 422


def test_cli_prints_a_table_and_json(monkeypatch, capsys):
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    monkeypatch.setattr(cli_main, "configure_logging", lambda *a, **k: None)
    _approved(_idea(["mastodon"]), "mastodon")

    cli_main.main(["stats", "--days", "7"])
    table = capsys.readouterr().out
    assert "mastodon" in table and "queue" in table.lower()

    cli_main.main(["stats", "--json"])
    assert json.loads(capsys.readouterr().out)["days"] == 30
