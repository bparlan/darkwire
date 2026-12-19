"""Publish safety fixes of AUDIT_2026-12-20_v2.0 (A1, A3, A4, A6, A7, A8, B5,
B10, D4, E2): one post never goes out twice, and every reader of the queue
agrees with the tick.

Nothing here reaches a platform: publishers are fakes, the session probe is
replaced, and the browser path stops before a browser launches.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from autonomedia import scheduler, stats
from autonomedia.browser.provider import profile_lock
from autonomedia.browser.session import write_session
from autonomedia.core import events, sessions
from autonomedia.core.config import settings
from autonomedia.core.database import (
    approve_content,
    archive_idea,
    claim_content_for_publish,
    clear_halt,
    close_connection,
    finish_publish_attempt,
    get_pool,
    halt_platform,
    init_db,
    mark_stale_attempts,
    platform_halts,
    publish_attempts,
    recent_failed_attempts,
    record_compose,
    record_publish_link,
    save_content,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.core.platform import base as platform_base
from autonomedia.core.status import FAILED, NEEDS_REVIEW, PUBLISHED
from autonomedia.publish import PublishConflict, check_publish_ready
from autonomedia.publish import run as publish_run


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "safety.db"))
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_MIN_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    init_db()
    try:
        yield
    finally:
        close_connection()


def _ready(platform: str = "mastodon", body: str = "Draft body.") -> tuple[str, str]:
    """An approved draft that is due, with a connected session."""
    idea_id = store_idea("topic", "Base content.", [platform], cooldown_hours=0)
    write_session(settings.profile_dir(platform), "@operator")
    content_id = save_content(idea_id, platform, body)["id"]
    approve_content(content_id)
    old = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    get_pool().execute(
        "UPDATE contents SET approved_at = ? WHERE id = ?", (old, content_id)
    )
    get_pool().commit()
    return idea_id, content_id


def _needs_review(content_id: str) -> int:
    attempt = claim_content_for_publish(content_id)
    assert attempt is not None
    finish_publish_attempt(attempt, content_id, NEEDS_REVIEW, error="no proof")
    return attempt


def _row(view: dict[str, Any], content_id: str) -> dict[str, Any]:
    return next(row for row in view["rows"] if row["content_id"] == content_id)


def _attempts(content_id: str) -> int:
    return int(
        get_pool()
        .execute(
            "SELECT COUNT(*) FROM post_history WHERE content_id = ?", (content_id,)
        )
        .fetchone()[0]
    )


async def _live_session(platform: str, **_: Any) -> dict[str, Any]:
    return sessions.session_state(platform)


# --- A1: a needs_review draft never goes out again by itself -----------------------
async def test_a_needs_review_draft_is_not_republished_after_the_halt_clears():
    _idea_id, content_id = _ready()
    _needs_review(content_id)
    assert "mastodon" in platform_halts()
    clear_halt("mastodon")  # the operator looked and cleared it (PLAYBOOK)

    async def forbidden(*_args: Any) -> dict[str, Any]:
        raise AssertionError("a needs_review draft must not be published again")

    assert await scheduler.run_tick(mode="live", publisher=forbidden) is None

    row = _row(scheduler.schedule_view(check_session=False), content_id)
    assert row["eligible"] is False
    assert row["blocked_reason"].startswith(scheduler.NEEDS_REVIEW_REASON)
    assert row["state"] == "blocked"
    assert "record its link" in row["next_action"]


def test_the_preflight_refuses_a_needs_review_draft_to_the_scheduler_only():
    _idea_id, content_id = _ready()
    _needs_review(content_id)
    clear_halt("mastodon")

    with pytest.raises(PublishConflict, match="needs review"):
        check_publish_ready(content_id, trigger="scheduler")
    # The dashboard's Retry (and Publish now) stay possible.
    content, _idea = check_publish_ready(content_id)
    assert content["id"] == content_id


async def test_run_publish_refuses_a_needs_review_draft_to_the_scheduler_and_cli(
    monkeypatch,
):
    monkeypatch.setenv("SCHEDULER_MODE", "live")
    _idea_id, content_id = _ready()
    _needs_review(content_id)
    clear_halt("mastodon")

    for trigger in ("scheduler", "cli"):
        result = await publish_run.run_publish(content_id, trigger)
        assert result["outcome"] == "rejected", trigger
        assert "needs review" in result["error"]
    assert _attempts(content_id) == 1


# --- A3: the claim itself refuses a published or needs_review draft ----------------
def test_the_claim_refuses_a_published_draft_unless_reposting():
    _idea_id, content_id = _ready()
    attempt = claim_content_for_publish(content_id)
    assert attempt is not None
    finish_publish_attempt(attempt, content_id, PUBLISHED, url="https://m.test/1")

    assert claim_content_for_publish(content_id) is None
    assert claim_content_for_publish(content_id, retry_review=True) is None
    assert claim_content_for_publish(content_id, repost=True) is not None


def test_the_claim_refuses_a_needs_review_draft_unless_an_operator_retries():
    _idea_id, content_id = _ready()
    _needs_review(content_id)

    assert claim_content_for_publish(content_id) is None
    retry = claim_content_for_publish(content_id, retry_review=True)
    assert retry is not None
    finish_publish_attempt(retry, content_id, FAILED, error="nothing clicked")
    # The operator's retry ended in a plain failure: the draft is queued again.
    assert claim_content_for_publish(content_id) is not None


# --- A4: the idempotency key is one per draft --------------------------------------
def test_the_idempotency_key_is_derived_from_the_content_only():
    assert publish_run.idempotency_key("c1", 7, repost=False) == "darkwire-c1"
    assert publish_run.idempotency_key("c1", 8, repost=False) == "darkwire-c1"
    # A deliberate repost is a new post, so it must not be deduplicated.
    assert publish_run.idempotency_key("c1", 9, repost=True) != "darkwire-c1"


# --- A6: the lock before the claim, the stale threshold, a guarded finish ---------
async def test_a_busy_profile_is_waited_for_before_anything_is_claimed(monkeypatch):
    _idea_id, content_id = _ready()
    monkeypatch.setattr(sessions, "ensure_live", _live_session)
    monkeypatch.setattr(publish_run, "PROFILE_LOCK_TIMEOUT_SECONDS", 0.05)
    lock = profile_lock(settings.profile_dir("mastodon"))

    async with lock:  # a connect or a session check holds the profile
        result = await publish_run.run_publish(content_id, "manual")

    assert result["outcome"] == "skipped"
    assert "busy" in result["error"]
    assert _attempts(content_id) == 0  # nothing claimed, so nothing to park


def test_the_stale_threshold_covers_the_slowest_possible_publish():
    slowest_key = platform_base.TYPING_KEY_DELAY_MS[1] / 1000
    slowest_pause = platform_base.TYPING_WORD_PAUSE_SECONDS[1]
    chars = publish_attempts.LONGEST_BODY_CHARS
    typing = chars * slowest_key + (chars // 2) * slowest_pause

    stale_seconds = publish_attempts.STALE_ATTEMPT_MINUTES * 60
    assert slowest_key <= publish_attempts.SLOWEST_KEY_SECONDS
    assert slowest_pause <= publish_attempts.SLOWEST_WORD_PAUSE_SECONDS
    assert typing < stale_seconds
    assert stale_seconds >= publish_attempts.LONGEST_PUBLISH_SECONDS


def _age(attempt: int, minutes: int) -> None:
    get_pool().execute(
        "UPDATE post_history SET created_at = datetime('now', ?) WHERE id = ?",
        (f"-{minutes} minutes", attempt),
    )
    get_pool().commit()


def test_a_slow_attempt_is_not_parked_before_the_longest_publish():
    _idea_id, content_id = _ready()
    attempt = claim_content_for_publish(content_id)
    assert attempt is not None
    _age(attempt, publish_attempts.STALE_ATTEMPT_MINUTES - 2)

    assert mark_stale_attempts() == 0


def test_finishing_a_parked_attempt_records_its_real_outcome():
    _idea_id, content_id = _ready()
    attempt = claim_content_for_publish(content_id)
    assert attempt is not None
    _age(attempt, publish_attempts.STALE_ATTEMPT_MINUTES + 1)
    assert mark_stale_attempts() == 1

    written = finish_publish_attempt(
        attempt, content_id, PUBLISHED, url="https://m.test/@o/1"
    )

    assert written is True
    status = (
        get_pool()
        .execute("SELECT status FROM post_history WHERE id = ?", (attempt,))
        .fetchone()[0]
    )
    assert status == PUBLISHED
    unparked = events.latest("publish.unparked")
    assert unparked is not None and unparked["attempt_id"] == attempt
    assert unparked["data"]["status"] == PUBLISHED


def test_a_closed_attempt_is_never_written_over():
    _idea_id, content_id = _ready()
    attempt = _needs_review(content_id)
    record_publish_link(content_id, attempt, "https://m.test/@o/9")

    written = finish_publish_attempt(attempt, content_id, FAILED, error="late")

    assert written is False
    row = (
        get_pool()
        .execute(
            "SELECT status, published_url FROM post_history WHERE id = ?", (attempt,)
        )
        .fetchone()
    )
    assert (row["status"], row["published_url"]) == (PUBLISHED, "https://m.test/@o/9")
    refused = events.latest("publish.finish_refused")
    assert refused is not None and refused["data"]["status"] == FAILED


# --- A7: a halt or mode change during a scheduler publish --------------------------
@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda: halt_platform("mastodon", "operator stop"), "platform halted"),
        (lambda: scheduler.set_mode("off"), "scheduler mode changed to off"),
    ],
)
async def test_a_halt_or_mode_change_during_the_probe_stops_the_scheduler(
    monkeypatch, change, expected
):
    monkeypatch.setenv("SCHEDULER_MODE", "live")
    _idea_id, content_id = _ready()

    async def probe_then_change(platform: str, **_: Any) -> dict[str, Any]:
        change()  # arrives while the session probe runs
        return sessions.session_state(platform)

    monkeypatch.setattr(sessions, "ensure_live", probe_then_change)

    result = await publish_run.run_publish(content_id, "scheduler")

    assert result["outcome"] == "rejected"
    assert expected in result["error"]
    assert _attempts(content_id) == 0


# --- A8: a draft the view does not list is refused ---------------------------------
def test_a_draft_of_an_archived_idea_is_refused_by_preflight_and_claim():
    idea_id, content_id = _ready()
    archive_idea(idea_id)

    with pytest.raises(PublishConflict, match="archived"):
        check_publish_ready(content_id)
    assert claim_content_for_publish(content_id) is None


def test_a_draft_missing_from_the_view_is_refused():
    idea_id, content_id = _ready()
    # The idea no longer targets mastodon: the view drops the draft.
    get_pool().execute(
        "UPDATE ideas SET platforms = ? WHERE id = ?",
        (json.dumps(["bluesky"]), idea_id),
    )
    get_pool().commit()

    with pytest.raises(PublishConflict, match="not in the queue"):
        check_publish_ready(content_id)


# --- B5 and D4: a refused or crashed publish steps aside, in the view itself -------
async def test_a_raising_publisher_passes_the_row_over_and_still_raises():
    _idea_id, first = _ready(body="First draft.")
    _idea_id, second = _ready(body="Second draft.")
    now = datetime.now(UTC)
    picked: list[str] = []

    async def crashing(content_id: str, _trigger: str) -> dict[str, Any]:
        picked.append(content_id)
        raise RuntimeError("database is locked")

    with pytest.raises(RuntimeError):
        await scheduler.run_tick(mode="live", now=now, publisher=crashing)

    passed = events.latest("scheduler.passed_over")
    assert passed is not None
    assert passed["content_id"] == picked[0]
    assert passed["data"]["outcome"] == "error"
    assert "database is locked" in passed["data"]["error"]

    # The next tick picks the other row instead of the same one again.
    with pytest.raises(RuntimeError):
        await scheduler.run_tick(
            mode="live", now=now + timedelta(minutes=1), publisher=crashing
        )
    assert set(picked) == {first, second}


async def test_the_view_shows_a_passed_over_row_waiting_until_its_hold_ends():
    _idea_id, content_id = _ready()
    now = datetime.now(UTC)

    async def refusing(_content_id: str, _trigger: str) -> dict[str, Any]:
        return {"outcome": "rejected", "error": "refused"}

    await scheduler.run_tick(mode="live", now=now, publisher=refusing)

    later = now + timedelta(minutes=5)
    view = scheduler.schedule_view(later, check_session=False)
    row = _row(view, content_id)
    until = now + scheduler.PASS_OVER_HOLD
    assert row["eligible"] is False
    assert row["state"] == "waiting"
    assert row["blocked_reason"].startswith(scheduler.PASSED_OVER_REASON)
    assert datetime.fromisoformat(row["next_due"]) == until
    assert scheduler.select_next(view) is None  # what /api/schedule shows

    after = scheduler.schedule_view(until + timedelta(minutes=1), check_session=False)
    assert _row(after, content_id)["eligible"] is True


def test_a_manual_publish_is_not_held_by_the_loops_step_aside():
    from autonomedia.publish.preflight import _ignore_manual_blocks

    assert _ignore_manual_blocks(f"{scheduler.PASSED_OVER_REASON} until later")


# --- B10: compose failures never count toward the three-failure halt ---------------
def test_only_publish_failures_count_toward_the_halt():
    idea_id, content_id = _ready()
    since = datetime.now(UTC) - timedelta(hours=24)
    for _ in range(3):
        record_compose(
            idea_id,
            "mastodon",
            success=False,
            error="no composer",
            content_id=content_id,
        )
    assert recent_failed_attempts(content_id, since=since) == 0

    attempt = claim_content_for_publish(content_id)
    assert attempt is not None
    finish_publish_attempt(attempt, content_id, FAILED, error="timeout")
    assert recent_failed_attempts(content_id, since=since) == 1


# --- E2: the rail's view is reused and the history read is bounded ----------------
def test_stats_reuse_a_view_they_are_given(monkeypatch):
    _ready()
    view = scheduler.schedule_view(check_session=False)

    def forbidden(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("a second schedule view was built")

    monkeypatch.setattr(stats, "schedule_view", forbidden)

    payload = stats.collect(days=1, view=view)

    assert payload["totals"]["queue"] == 1


def test_stats_read_old_history_only_as_the_last_publish_per_pair():
    idea_id = store_idea(
        "weekly", "Base.", ["mastodon"], cooldown_hours=0, kind=RECURRING
    )
    content_id = save_content(idea_id, "mastodon", "Weekly.")["id"]
    now = datetime.now(UTC)
    for days_ago in (200, 100, 40):
        get_pool().execute(
            "INSERT INTO post_history (idea_id, platform, status, content_id, "
            "last_posted_at) VALUES (?, 'mastodon', 'published', ?, ?)",
            (idea_id, content_id, (now - timedelta(days=days_ago)).isoformat()),
        )
    get_pool().commit()

    assert stats._published_rows(now - timedelta(days=30)) == []
    [last] = stats._last_recurring_publishes()
    assert last["last_posted_at"] == (now - timedelta(days=40)).isoformat()
    [pair] = stats.recurring_due(now)
    assert pair["days_since"] == 40


def test_rail_passes_its_view_to_stats(monkeypatch):
    from autonomedia import rail

    seen: dict[str, Any] = {}
    real = stats.collect

    def spy(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(stats, "collect", spy)
    rail.rail_payload()

    assert seen.get("view") is not None
