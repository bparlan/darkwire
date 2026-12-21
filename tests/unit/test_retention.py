"""P1.6: retention keeps the runtime bounded without losing history.

* Events older than ``events_days`` are written to a gzip JSONL archive
  (one file per month) and only then deleted: archive, never delete (D9).
* Screenshots older than ``screenshots_days`` are deleted, except the
  evidence of a published post, which is the proof and stays.
* The maintenance loop runs it once a day and records ``retention.pruned``;
  ``autonomedia-ideas retention --dry-run`` reports without touching anything.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from autonomedia.cli import main as cli_main
from autonomedia.core import backup, events, retention
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    get_pool,
    init_db,
    runtime_flag,
    save_content,
    store_idea,
)

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(retention, "SCREENSHOT_DIR", tmp_path / "screenshots")
    monkeypatch.setattr(retention, "ARCHIVE_DIR", tmp_path / "archive")
    (tmp_path / "screenshots").mkdir()
    init_db()


def _event_at(kind: str, at: datetime, **data) -> int:
    event_id = events.record(kind, **data)
    get_pool().execute(
        "UPDATE events SET ts = ? WHERE id = ?",
        (at.isoformat(timespec="milliseconds"), event_id),
    )
    get_pool().commit()
    return event_id


def _shot(name: str, age_days: float) -> os.PathLike:
    path = retention.SCREENSHOT_DIR / name
    path.write_bytes(b"\x89PNG" + b"0" * 100)
    stamp = (NOW - timedelta(days=age_days)).timestamp()
    os.utime(path, (stamp, stamp))
    return path


def _archived(path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


# --- events ---------------------------------------------------------------------
def test_old_events_are_archived_by_month_then_deleted():
    _event_at("settings.reset", NOW - timedelta(days=400), setting="a")  # 2025-11
    _event_at("settings.reset", NOW - timedelta(days=375), setting="b")  # 2025-12
    _event_at("settings.reset", NOW - timedelta(days=376), setting="c")  # 2025-12
    kept = _event_at("settings.reset", NOW - timedelta(days=10), setting="d")

    result = retention.run(now=NOW)

    assert result["events_archived"] == 3
    names = sorted(path.name for path in retention.ARCHIVE_DIR.glob("*.jsonl.gz"))
    assert names == ["events-2025-11.jsonl.gz", "events-2025-12.jsonl.gz"]
    december = _archived(retention.ARCHIVE_DIR / "events-2025-12.jsonl.gz")
    assert sorted(row["data"]["setting"] for row in december) == ["b", "c"]
    assert december[0]["kind"] == "settings.reset"
    remaining = [row[0] for row in get_pool().execute("SELECT id FROM events")]
    assert kept in remaining
    assert (
        len(
            get_pool()
            .execute("SELECT id FROM events WHERE kind = 'settings.reset'")
            .fetchall()
        )
        == 1
    )


def test_a_second_run_appends_to_the_same_month_archive():
    _event_at("settings.reset", NOW - timedelta(days=375), setting="first")
    retention.run(now=NOW)
    _event_at("settings.reset", NOW - timedelta(days=376), setting="second")
    retention.run(now=NOW)

    rows = _archived(retention.ARCHIVE_DIR / "events-2025-12.jsonl.gz")
    assert sorted(row["data"]["setting"] for row in rows) == ["first", "second"]


def test_a_run_that_crashed_before_deleting_does_not_duplicate(monkeypatch):
    """Audit v2.0 B15: rows already archived are skipped on the next run."""
    _event_at("settings.reset", NOW - timedelta(days=375), setting="once")
    real_write = retention._write_month

    def write_then_crash(path, items):
        real_write(path, items)
        raise OSError("disk full after the write")

    monkeypatch.setattr(retention, "_write_month", write_then_crash)
    with pytest.raises(OSError):
        retention.run(now=NOW)
    monkeypatch.setattr(retention, "_write_month", real_write)

    retention.run(now=NOW)  # the rows are still in the database: run again

    rows = _archived(retention.ARCHIVE_DIR / "events-2025-12.jsonl.gz")
    assert [row["data"]["setting"] for row in rows] == ["once"]
    assert not list(retention.ARCHIVE_DIR.glob("*.partial"))


def test_events_days_is_an_operator_setting():
    registry.save({"events_days": 30})
    _event_at("settings.reset", NOW - timedelta(days=40), setting="old")

    assert retention.run(now=NOW)["events_archived"] == 1


# --- screenshots -------------------------------------------------------------------
def test_old_screenshots_go_but_published_proof_stays():
    idea_id = store_idea("Topic", "Body", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft")["id"]
    approve_content(content_id)
    proof = _shot("proof_publish_evidence.png", 200)
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "evidence_path) VALUES (?, 'mastodon', 'published', ?, ?)",
        (idea_id, content_id, str(proof)),
    )
    get_pool().commit()
    old_failure = _shot("connect-x_failure.png", 120)
    recent = _shot("compose_recent.png", 10)

    result = retention.run(now=NOW)

    assert not old_failure.exists()
    assert proof.exists()
    assert recent.exists()
    assert result["screenshots_deleted"] == 1
    assert result["screenshots_kept_as_proof"] == 1
    assert result["bytes_freed"] > 0


def test_proof_stored_as_a_project_relative_path_is_recognised(monkeypatch, tmp_path):
    monkeypatch.setattr(retention, "project_path", lambda value: tmp_path / value)
    proof = _shot("relative_proof.png", 200)
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, evidence_path) "
        "VALUES ('i', 'x', 'published', ?)",
        (f"screenshots/{proof.name}",),
    )
    get_pool().commit()

    retention.run(now=NOW)

    assert proof.exists()


def test_only_image_and_page_dumps_are_considered():
    keep = retention.SCREENSHOT_DIR / ".gitkeep"
    keep.write_text("")
    stamp = (NOW - timedelta(days=400)).timestamp()
    os.utime(keep, (stamp, stamp))

    retention.run(now=NOW)

    assert keep.exists()


# --- dry run, event, loop, CLI -------------------------------------------------------
def test_dry_run_reports_and_changes_nothing():
    _event_at("settings.reset", NOW - timedelta(days=400), setting="a")
    shot = _shot("old.png", 200)

    result = retention.run(now=NOW, dry_run=True)

    assert result["events_archived"] == 1
    assert result["screenshots_deleted"] == 1
    assert shot.exists()
    assert not retention.ARCHIVE_DIR.exists()
    assert events.latest("retention.pruned") is None


def test_a_run_that_pruned_something_is_recorded():
    _shot("old.png", 200)
    retention.run(now=NOW)

    pruned = events.latest("retention.pruned")
    assert pruned is not None
    assert pruned["data"]["screenshots_deleted"] == 1


def test_a_run_with_nothing_to_do_records_nothing():
    retention.run(now=NOW)
    assert events.latest("retention.pruned") is None
    assert runtime_flag("retention_at") is not None  # but the run is remembered


def test_retention_is_due_once_a_day():
    assert retention.due(None, NOW)
    assert not retention.due(NOW - timedelta(hours=5), NOW)
    assert retention.due(NOW - timedelta(hours=21), NOW)


async def test_the_maintenance_loop_runs_retention(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(backup, "backup_due", lambda *_a: False)
    monkeypatch.setattr(retention, "run", lambda **_k: calls.append("run") or {})
    stop = asyncio.Event()
    task = asyncio.create_task(backup.run_maintenance(stop, interval=0.01))
    for _ in range(100):
        if calls:
            break
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, 2)

    assert calls[:1] == ["run"]


async def test_a_failing_retention_run_is_recorded_and_the_loop_survives(monkeypatch):
    monkeypatch.setattr(backup, "backup_due", lambda *_a: False)

    def broken(**_kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(retention, "run", broken)
    stop = asyncio.Event()
    task = asyncio.create_task(backup.run_maintenance(stop, interval=0.01))
    for _ in range(100):
        if events.latest("retention.failed"):
            break
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, 2)

    assert "disk gone" in events.latest("retention.failed")["data"]["error"]


def test_cli_dry_run(monkeypatch, capsys):
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    monkeypatch.setattr(cli_main, "configure_logging", lambda *a, **k: None)
    shot = _shot("old.png", 200)

    cli_main.main(["retention", "--dry-run"])

    out = capsys.readouterr().out
    assert "dry run" in out and "1 screenshot" in out
    assert shot.exists()


def test_answered_and_stale_chat_proposals_go_rule_cards_stay():
    """Audit v3.0 B8: chat cards are pruned; decided rule cards keep closing theirs."""
    from autonomedia.observe import store

    def chat_card(created_days: float, decided_days: float | None) -> int:
        card = store.add_chat_proposal(
            "ideas.create", {"topic": "t"}, title="t", why="w", question="q"
        )
        created = (NOW - timedelta(days=created_days)).isoformat()
        decided = (
            None
            if decided_days is None
            else (NOW - timedelta(days=decided_days)).isoformat()
        )
        status = "open" if decided is None else "dismissed"
        get_pool().execute(
            "UPDATE suggestions SET created_at = ?, decided_at = ?, status = ? "
            "WHERE id = ?",
            (created, decided, status, card["id"]),
        )
        get_pool().commit()
        return int(card["id"])

    old_answered = chat_card(60, retention.CHAT_DECIDED_DAYS + 1)
    new_answered = chat_card(60, retention.CHAT_DECIDED_DAYS - 1)
    stale_open = chat_card(retention.CHAT_OPEN_DAYS + 1, None)
    fresh_open = chat_card(retention.CHAT_OPEN_DAYS - 1, None)
    store.sync_cards(
        [
            {
                "key": "window::posting_windows",
                "rule": "window",
                "title": "t",
                "action": "settings.set",
                "input": {"key": "posting_windows", "value": "any"},
            }
        ]
    )
    (rule,) = store.list_cards()
    store.decide(rule["id"], store.DISMISSED)
    get_pool().execute(
        "UPDATE suggestions SET decided_at = ? WHERE id = ?",
        ((NOW - timedelta(days=365)).isoformat(), rule["id"]),
    )
    get_pool().commit()

    assert retention.run(now=NOW, dry_run=True)["chat_cards_deleted"] == 2
    assert retention.run(now=NOW)["chat_cards_deleted"] == 2

    left = {row[0] for row in get_pool().execute("SELECT id FROM suggestions")}
    assert left == {new_answered, fresh_open, rule["id"]}
    assert old_answered not in left and stale_open not in left
