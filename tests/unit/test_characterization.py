"""Characterization tests: pin today's behaviour before the modular refactor.

These tests record what the code does *now*, including behaviour the audit
(``AUDIT_2026-12-19_v1.0.md``; "audit item A3" etc. below) flags as
questionable (each such case says so). They are a safety net for
moving code around, not a statement that the behaviour is right: a refactor
must keep them green, and a deliberate behaviour fix updates the test that
pins it in the same change.

Golden files live in ``tests/fixtures/characterization/``. After an intended
change, regenerate them with::

    CHARACTERIZATION_UPDATE=1 uv run python -m pytest \
        tests/unit/test_characterization.py

and review the diff like any other code change.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from autonomedia import scheduler
from autonomedia.browser.session import write_session
from autonomedia.content.brands import UNRESOLVED_CLOSE, UNRESOLVED_MARKER
from autonomedia.core import database, events
from autonomedia.core.config import settings
from autonomedia.core.database import (
    approve_content,
    approve_idea,
    approve_latest_contents_for_idea,
    close_connection,
    get_content,
    get_idea,
    get_pool,
    init_db,
    pause_content,
    reject_content,
    save_content,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "characterization"
UPDATE = os.environ.get("CHARACTERIZATION_UPDATE") == "1"

NOW = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:\d{2}|Z)?"
)


def _golden(name: str, actual: Any) -> None:
    """Compare ``actual`` with the stored golden JSON (or rewrite it on update)."""
    path = GOLDEN_DIR / name
    text = json.dumps(actual, indent=2, sort_keys=True, default=str) + "\n"
    if UPDATE or not path.exists():
        if not UPDATE:
            pytest.fail(
                f"missing golden file {path}; run with CHARACTERIZATION_UPDATE=1"
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return
    assert json.loads(text) == json.loads(path.read_text(encoding="utf-8"))


def _scrub(value: Any, labels: dict[str, str]) -> Any:
    """Replace ids with stable labels and wall-clock timestamps with ``<ts>``."""
    if isinstance(value, dict):
        return {key: _scrub(item, labels) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub(item, labels) for item in value]
    if isinstance(value, str):
        text = UUID.sub(lambda m: labels.get(m.group(0), "<uuid>"), value)
        return TIMESTAMP.sub("<ts>", text)
    if isinstance(value, float):
        return round(value, 3)
    return value


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "characterization.db"))
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_PLATFORM_CAPS", '{"mastodon": 50, "bluesky": 50}')
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    monkeypatch.setenv("TIMEZONE", "UTC")
    # Ids feed the day's seeded shuffle (``scheduler._turn_key``); random
    # UUIDs would make tie-breaks, and so the pinned order, vary per run.
    counter = iter(range(1, 1_000_000))
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=next(counter)))
    init_db()
    try:
        yield
    finally:
        close_connection()


def _set(table: str, row_id: str, **values: Any) -> None:
    assignments = ", ".join(f"{column} = ?" for column in values)
    get_pool().execute(
        f"UPDATE {table} SET {assignments} WHERE id = ?", (*values.values(), row_id)
    )
    get_pool().commit()


def _approved(topic: str, platform: str, body: str, **idea: Any) -> tuple[str, str]:
    """An approved draft whose approval predates ``NOW`` by two days."""
    idea_id = store_idea(topic, "Base.", [platform], cooldown_hours=0, **idea)
    content_id = save_content(idea_id, platform, body)["id"]
    approve_content(content_id)
    _set("contents", content_id, approved_at=(NOW - timedelta(days=2)).isoformat())
    return idea_id, content_id


def _published_earlier(idea_id: str, platform: str, days_ago: float) -> None:
    """An older, published variant of the same idea × platform pair."""
    old = save_content(idea_id, platform, "Older.", new_line=True)["id"]
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "last_posted_at) VALUES (?, ?, 'published', ?, ?)",
        (idea_id, platform, old, (NOW - timedelta(days=days_ago)).isoformat()),
    )
    get_pool().commit()


def _scenario() -> dict[str, str]:
    """One row of each kind the scheduler distinguishes; returns id → label."""
    labels: dict[str, str] = {}

    def keep(name: str, idea_id: str, content_id: str | None = None) -> None:
        labels[idea_id] = f"idea:{name}"
        if content_id:
            labels[content_id] = f"content:{name}"

    idea, content = _approved("plain", "mastodon", "A plain draft.")
    keep("plain", idea, content)

    idea, content = _approved("overdue", "mastodon", "Recurring draft.", kind=RECURRING)
    _published_earlier(idea, "mastodon", 35)
    keep("overdue", idea, content)

    # Audit item A3 (fixed): the view applies the preflight's body rules, so
    # an unresolved brand token blocks the row instead of ranking it.
    marker = f"Hello {UNRESOLVED_MARKER}acme{UNRESOLVED_CLOSE} there."
    idea, content = _approved("marker", "bluesky", marker)
    keep("marker", idea, content)

    idea, content = _approved("paused", "bluesky", "Paused draft.")
    pause_content(content)
    keep("paused", idea, content)

    idea = store_idea("unapproved", "Base.", ["mastodon"], cooldown_hours=0)
    content = save_content(idea, "mastodon", "Waiting for approval.")["id"]
    keep("unapproved", idea, content)
    return labels


# --- scheduler view ---------------------------------------------------------------
def test_schedule_view_rows_and_summary_are_pinned(db):
    labels = _scenario()

    view = scheduler.schedule_view(NOW, check_session=False)

    _golden("schedule_view.json", _scrub(view, labels))


def test_schedule_view_is_deterministic_for_a_fixed_clock(db):
    _scenario()
    first = scheduler.schedule_view(NOW, check_session=False)
    second = scheduler.schedule_view(NOW, check_session=False)
    assert first == second


def test_rank_order_overdue_then_turn_taking(db):
    labels = _scenario()
    view = scheduler.schedule_view(NOW, check_session=False)
    ranked = sorted(
        (row for row in view["rows"] if row.get("rank")), key=lambda r: r["rank"]
    )
    # Overdue recurring first; then turn-taking. The marker draft is not
    # ranked: its own preflight would refuse it (audit item A3).
    assert [labels[row["content_id"]] for row in ranked] == [
        "content:overdue",
        "content:plain",
    ]


def test_rail_payload_is_pinned(db):
    from autonomedia import rail

    labels = _scenario()

    payload = rail.rail_payload(NOW)

    _golden("rail_payload.json", _scrub(payload, labels))


def test_review_queue_is_pinned(db):
    from autonomedia import review

    labels = _scenario()

    _golden("review_queue.json", _scrub(review.queue(), labels))


async def test_generate_drafts_lets_an_unexpected_error_escape(db, monkeypatch):
    """Pins audit item B10: only ``RewriteError`` and ``ValueError`` are
    handled per platform; anything else aborts the whole backlog run. Since
    the B10 fix the failure is recorded as ``draft.failed`` before it escapes."""
    from autonomedia.content import generate

    store_idea("first", "Base.", ["mastodon"])
    store_idea("second", "Base.", ["bluesky"])
    calls: list[str] = []

    async def broken(idea: dict[str, Any], platform: str) -> None:
        calls.append(platform)
        raise RuntimeError("unexpected")

    monkeypatch.setattr(generate, "ensure_draft", broken)

    with pytest.raises(RuntimeError):
        await generate.generate_drafts()
    assert len(calls) == 1
    failed = events.recent(kinds=["draft.failed"])
    assert len(failed) == 1
    assert failed[0]["platform"] == calls[0]
    assert failed[0]["data"] == {
        "outcome": "error",
        "error": "RuntimeError: unexpected",
    }


# --- run_tick and publish -------------------------------------------------------------
async def test_a_draft_its_preflight_rejects_is_never_picked(db, monkeypatch):
    """Pins the audit item A3 fix in the view: a draft with an unresolved
    brand token is blocked with the preflight's own reason, so the tick picks
    the clean row behind it instead of the same refused row every tick."""
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "bluesky")
    marker = f"Hi {UNRESOLVED_MARKER}acme{UNRESOLVED_CLOSE}."
    _, marked = _approved("marker", "bluesky", marker)
    _, clean = _approved("clean", "bluesky", "A clean draft.")
    write_session(settings.profile_dir("bluesky"), "@me")
    picked: list[str] = []

    async def publisher(cid: str, _trigger: str) -> dict[str, Any]:
        picked.append(cid)
        return {"outcome": "published", "content_id": cid}

    view = scheduler.schedule_view(NOW, check_session=False)
    row = next(item for item in view["rows"] if item["content_id"] == marked)
    assert not row["eligible"] and row["rank"] is None
    assert row["state"] == "blocked"
    assert row["blocked_reason"] == (
        f"bluesky draft still contains an unresolved brand token "
        f"{UNRESOLVED_MARKER}acme{UNRESOLVED_CLOSE}; fix the handle and re-render"
    )
    assert row["next_action"] == "Fix the handle in Brands, then re-render the draft."

    selected = await scheduler.run_tick(mode="live", publisher=publisher, now=NOW)

    assert selected is not None and selected["content_id"] == clean
    assert picked == [clean]


async def test_a_rejected_publish_steps_aside_for_the_next_row(db, monkeypatch):
    """Pins the audit item A3 fix in the tick: a publish the tick sees
    rejected (or skipped) records ``scheduler.passed_over`` and the row steps
    aside for ``PASS_OVER_HOLD``; the next tick picks the next eligible row.
    Once the hold ends the row is tried again."""
    from autonomedia.scheduler import tick

    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "bluesky")
    _approved("first", "bluesky", "First draft.")
    _approved("second", "bluesky", "Second draft.")
    write_session(settings.profile_dir("bluesky"), "@me")
    picked: list[str] = []

    async def refusing(cid: str, _trigger: str) -> dict[str, Any]:
        picked.append(cid)
        return {"outcome": "rejected", "content_id": cid, "error": "refused"}

    first = await scheduler.run_tick(mode="live", publisher=refusing, now=NOW)
    second = await scheduler.run_tick(
        mode="live", publisher=refusing, now=NOW + timedelta(minutes=1)
    )
    later = NOW + tick.PASS_OVER_HOLD + timedelta(minutes=1)
    third = await scheduler.run_tick(mode="live", publisher=refusing, now=later)

    assert first is not None and second is not None and third is not None
    assert first["content_id"] != second["content_id"]
    assert third["content_id"] == first["content_id"]
    assert picked == [first["content_id"], second["content_id"], first["content_id"]]
    passed = events.recent(kinds=["scheduler.passed_over"])
    assert [event["content_id"] for event in passed] == picked[::-1]
    assert passed[-1]["level"] == "warning"
    assert passed[-1]["data"]["outcome"] == "rejected"
    assert passed[-1]["data"]["error"] == "refused"
    assert database.platform_halts() == {}


async def test_a_live_tick_without_a_publisher_publishes_nothing(db, monkeypatch):
    """Pins the audit item B4 fix: the scheduler never imports ``publish``;
    without an injected publisher a live tick records ``no_publisher``."""
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "bluesky")
    _approved("only", "bluesky", "Only draft.")
    write_session(settings.profile_dir("bluesky"), "@me")

    assert await scheduler.run_tick(mode="live", now=NOW) is None

    decision = events.latest("scheduler.decision")
    assert decision is not None and decision["data"]["action"] == "no_publisher"
    assert get_pool().execute("SELECT COUNT(*) FROM post_history").fetchone()[0] == 0


async def test_three_failures_in_a_day_pause_and_halt(db, monkeypatch):
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    _, content_id = _approved("fails", "mastodon", "Draft.")
    write_session(settings.profile_dir("mastodon"), "@me")

    async def failing(cid: str, _trigger: str) -> dict[str, Any]:
        attempt = database.claim_content_for_publish(cid)
        database.finish_publish_attempt(attempt, cid, "failed", error="boom")
        return {"outcome": "failed"}

    for _ in range(3):
        await scheduler.run_tick(mode="live", publisher=failing, now=NOW)

    assert get_content(content_id)["paused_at"] is not None
    assert "mastodon" in database.platform_halts()


# --- data layer edge cases flagged by the audit -----------------------------------
def test_bulk_approve_leaves_a_rejected_newest_draft_rejected(db):
    """Pins the fix for audit item B5: the bulk path reports a rejected newest
    row under ``rejected`` and leaves it unapproved and still rejected."""
    idea_id = store_idea("bulk", "Base.", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft.")["id"]
    reject_content(content_id)

    result = approve_latest_contents_for_idea(idea_id)

    assert result["approved"] == []
    assert [row["id"] for row in result["rejected"]] == [content_id]
    row = (
        get_pool()
        .execute(
            "SELECT approved_at, rejected_at FROM contents WHERE id = ?", (content_id,)
        )
        .fetchone()
    )
    assert row["approved_at"] is None
    assert row["rejected_at"] is not None


def test_the_publish_switch_clears_a_rejection_it_approves(db):
    idea_id = store_idea("switch", "Base.", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft.")["id"]
    reject_content(content_id)

    database.set_platform_publish_state(idea_id, "mastodon", True)

    row = (
        get_pool()
        .execute(
            "SELECT approved_at, rejected_at FROM contents WHERE id = ?", (content_id,)
        )
        .fetchone()
    )
    assert row["approved_at"] is not None
    assert row["rejected_at"] is None


def test_bulk_approve_skips_operator_edits(db):
    idea_id = store_idea("bulk", "Base.", ["mastodon", "bluesky"])
    generated = save_content(idea_id, "mastodon", "Generated.")["id"]
    edited = save_content(idea_id, "bluesky", "Edited.", provider="operator")["id"]

    result = approve_latest_contents_for_idea(idea_id)

    assert [row["id"] for row in result["approved"]] == [generated]
    assert [row["id"] for row in result["skipped"]] == [edited]


def test_approval_timestamps_use_one_format(db):
    """Pins the fix for audit item B6: every approval path stores SQLite's
    ``YYYY-MM-DD HH:MM:SS`` (UTC), the format ``CURRENT_TIMESTAMP`` writes."""
    sqlite_style = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    single_idea = store_idea("single", "Base.", ["mastodon"])
    single = save_content(single_idea, "mastodon", "One.")["id"]
    approve_content(single)
    assert sqlite_style.match(get_content(single)["approved_at"])
    assert sqlite_style.match(get_idea(single_idea)["approved_at"])

    bulk_idea = store_idea("bulk", "Base.", ["bluesky"])
    bulk = save_content(bulk_idea, "bluesky", "Two.")["id"]
    approve_latest_contents_for_idea(bulk_idea)
    assert sqlite_style.match(get_content(bulk)["approved_at"])

    switch_idea = store_idea("switch", "Base.", ["mastodon"])
    switched = save_content(switch_idea, "mastodon", "Three.")["id"]
    database.set_platform_publish_state(switch_idea, "mastodon", True)
    assert sqlite_style.match(get_content(switched)["approved_at"])

    fresh_idea = store_idea("fresh", "Base.", ["mastodon"])
    approve_idea(fresh_idea, "mastodon")
    assert sqlite_style.match(get_idea(fresh_idea)["approved_at"])


def test_async_facade_runs_in_a_worker_thread(db):
    """Pins audit item A1 (fixed in step 6): ``async_*`` wrappers run the sync
    function in a worker thread, so SQLite never blocks the event loop."""
    import asyncio
    import threading

    seen: list[int] = []
    real = database.get_idea

    def spy(idea_id: str) -> Any:
        seen.append(threading.get_ident())
        return real(idea_id)

    wrapped = database._to_async(spy)
    assert asyncio.run(wrapped("missing")) is None
    assert len(seen) == 1 and seen[0] != threading.get_ident()
    # Every exported async_* wrapper is built by _to_async, so the above holds
    # for each of them.
    wrappers = {
        name: value
        for name, value in vars(database).items()
        if name.startswith("async_") and callable(value)
    }
    assert wrappers
    assert {
        name: value.__qualname__
        for name, value in wrappers.items()
        if value.__qualname__ != "_to_async.<locals>.wrapper"
    } == {}


# --- public surfaces the refactor must keep ------------------------------------------
def test_http_routes_are_pinned():
    from autonomedia.web.app import app

    routes = sorted(
        f"{method} {route.path}"
        for route in app.routes
        for method in sorted(getattr(route, "methods", None) or {"MOUNT"})
    )
    _golden("http_routes.json", routes)


def test_cli_commands_and_options_are_pinned():
    from autonomedia.cli.main import build_parser

    def describe(parser: argparse.ArgumentParser) -> dict[str, Any]:
        options: list[str] = []
        commands: dict[str, Any] = {}
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, sub in sorted(action.choices.items()):
                    commands[name] = describe(sub)
            elif not isinstance(action, argparse._HelpAction):
                options.append("/".join(action.option_strings) or f"<{action.dest}>")
        return {"options": sorted(options), "commands": commands}

    _golden("cli_parser.json", describe(build_parser()))


def test_database_public_api_is_pinned():
    names = sorted(
        name
        for name, value in vars(database).items()
        if not name.startswith("_")
        and callable(value)
        and str(getattr(value, "__module__", "")).startswith(database.__name__)
    )
    _golden("database_api.json", names)
