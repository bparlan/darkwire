"""Contract tests for the content scheduler and the read-only history API.

A tick reads approved ``contents`` rows, selects the most overdue eligible one,
and in live mode calls the publisher exactly once. Dry mode only reports the
choice. Repeated failures pause the content and raise the halt.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import scheduler
from autonomedia.browser.session import write_session
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    approve_content,
    archive_idea,
    claim_content_for_publish,
    close_connection,
    finish_publish_attempt,
    get_content,
    get_pool,
    init_db,
    platform_halts,
    runtime_flag,
    save_content,
    schedule_snapshot,
    store_idea,
)
from autonomedia.core.database.publish_attempts import STALE_ATTEMPT_MINUTES
from autonomedia.core.status import (
    ATTEMPTING,
    FAILED,
    NEEDS_REVIEW,
    POSTED,
    PUBLISHED,
)
from autonomedia.scheduler import __main__ as scheduler_entry
from autonomedia.web.main import app


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Run every query against a throwaway database and profile root."""
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "scheduler.db"))
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    monkeypatch.setenv("MASTODON_BROWSER_DATA_DIR", str(tmp_path / "mastodon"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    init_db()
    try:
        yield get_pool()
    finally:
        close_connection()


@pytest.fixture
def client(db) -> TestClient:
    """HTTP client bound to the throwaway database from ``db``."""
    return TestClient(app)


def _due_content(
    platform: str = "mastodon",
    *,
    session: bool = True,
    link_url: str | None = None,
) -> tuple[str, str]:
    """Store an approved content row on ``platform`` that is due now.

    ``session=False`` leaves the profile directory absent, so dry runs have no
    browser session to discover. ``link_url`` is recorded on the idea, which
    is what the link-window gate compares across platforms.
    """
    idea_id = store_idea("topic", "Base content.", [platform])
    conn = get_pool()
    if link_url is not None:
        conn.execute("UPDATE ideas SET link_url = ? WHERE id = ?", (link_url, idea_id))
        conn.commit()
    if session:
        write_session(settings.profile_dir(platform), "@operator")
    content_id = save_content(idea_id, platform, "Draft body.")["id"]
    approve_content(content_id)
    old = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    conn.execute("UPDATE contents SET approved_at = ? WHERE id = ?", (old, content_id))
    conn.commit()
    return idea_id, content_id


def test_main_configures_logging_then_awaits_the_loop(monkeypatch):
    calls: list[str] = []

    async def fake_loop(**_kwargs) -> None:
        calls.append("loop")

    monkeypatch.setattr(scheduler.loop, "run_scheduler", fake_loop)
    # main() loads .env; the operator's file must not leak into the suite.
    monkeypatch.setattr(scheduler_entry, "load_settings", lambda: None)
    monkeypatch.setattr(
        scheduler_entry, "configure_logging", lambda *a, **k: calls.append("logging")
    )

    scheduler_entry.main()

    assert calls == ["logging", "loop"]


def test_run_scheduler_is_an_async_loop():
    assert scheduler.run_scheduler.__doc__ is not None
    result = scheduler.run_scheduler()
    result.close()  # never awaited: the loop only ends on cancellation


async def test_dry_tick_selects_without_publishing(db):
    _idea_id, content_id = _due_content()

    async def forbidden(*_args):
        raise AssertionError("dry mode must not publish")

    selected = await scheduler.run_tick(
        mode="dry", now=datetime.now(UTC), publisher=forbidden
    )

    assert selected is not None
    assert selected["content_id"] == content_id


async def test_dry_tick_selects_without_any_browser_session(db):
    """Dry runs work with no profile: they must not demand a live session."""
    _idea_id, content_id = _due_content(session=False)

    async def forbidden(*_args):
        raise AssertionError("dry mode must not publish")

    selected = await scheduler.run_tick(
        mode="dry", now=datetime.now(UTC), publisher=forbidden
    )

    assert selected is not None
    assert selected["content_id"] == content_id


async def test_dry_tick_skips_a_compose_only_platform(db, monkeypatch):
    """Dry mode previews the live choice, so it must not select compose-only rows."""
    _idea_id, _linkedin_content = _due_content("linkedin", session=False)
    _idea_id, mastodon_content = _due_content(session=False)
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon")

    async def forbidden(*_args):
        raise AssertionError("dry mode must not publish")

    selected = await scheduler.run_tick(
        mode="dry", now=datetime.now(UTC), publisher=forbidden
    )

    assert selected is not None
    assert selected["content_id"] == mastodon_content


def test_schedule_mode_endpoint_persists_an_operator_override(client, db, monkeypatch):
    """The rail's mode buttons must change the mode a running loop reads."""
    monkeypatch.setenv("SCHEDULER_MODE", "off")

    response = client.post("/api/schedule/mode", json={"mode": "dry"})

    assert response.status_code == 200
    body = response.json()
    assert (body["mode"], body["mode_source"]) == ("dry", "operator")
    assert body["configured_mode"] == "off"
    assert registry.resolve("scheduler_mode") == ("dry", "db")
    assert client.get("/api/schedule").json()["mode"] == "dry"


def test_schedule_mode_endpoint_rejects_an_unknown_mode(client, db):
    """Only the three scheduler modes are accepted; typos never act."""
    response = client.post("/api/schedule/mode", json={"mode": "publish"})

    assert response.status_code == 422
    assert registry.resolve("scheduler_mode")[1] != "db"


async def test_scheduler_loop_uses_the_persisted_operator_mode(db, monkeypatch):
    """An override set from the rail takes effect without a process restart."""
    monkeypatch.setenv("SCHEDULER_MODE", "off")
    scheduler.set_mode("dry")
    captured: dict = {}

    class _LoopStopped(Exception):
        pass

    async def fake_tick(**kwargs):
        captured.update(kwargs)

    async def stop_sleep(_seconds):
        raise _LoopStopped

    monkeypatch.setattr(scheduler.loop, "run_tick", fake_tick)
    monkeypatch.setattr(scheduler.loop.asyncio, "sleep", stop_sleep)

    with pytest.raises(_LoopStopped):
        await scheduler.run_scheduler()

    assert captured["mode"] == "dry"


def test_schedule_halt_endpoint_sets_and_clears_the_reason(client, db):
    """Halt now must block scheduling with the operator's reason."""
    response = client.post(
        "/api/schedule/halt", json={"reason": "operator maintenance"}
    )

    assert response.status_code == 200
    assert response.json() == {"halted": "operator maintenance", "platform": None}
    assert runtime_flag("halt") == "operator maintenance"
    assert client.get("/api/schedule").json()["halted"] == "operator maintenance"

    cleared = client.post("/api/schedule/clear-halt")

    assert cleared.status_code == 200
    assert cleared.json() == {"halted": False, "platform": None}
    assert runtime_flag("halt") is None


def test_schedule_view_blocks_a_compose_only_platform(db, monkeypatch):
    """The UI must show why an approved row on a compose-only platform waits."""
    _idea_id, content_id = _due_content("linkedin", session=False)
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon")

    view = scheduler.schedule_view(datetime.now(UTC), check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)

    expected = "platform linkedin is compose-only (PUBLISH_PLATFORMS)"
    assert row["blocked_reason"] == expected
    assert scheduler.select_next(view) is None


def test_schedule_view_reports_dry_rows_as_waiting_not_actionable(db, monkeypatch):
    """A due row in dry mode is waiting on the mode, not blocked or ready."""
    _idea_id, content_id = _due_content()
    monkeypatch.setenv("SCHEDULER_MODE", "dry")

    view = scheduler.schedule_view(datetime.now(UTC), check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)

    assert row["state"] == "waiting"
    assert row["state_reason"] == "scheduler mode is dry"
    assert row["actionable"] is False
    assert view["counts"]["waiting"] == 1
    assert view["counts"]["actionable"] == 0


def test_schedule_view_marks_a_live_due_row_actionable(db, monkeypatch):
    """With live mode and publishing on, the gate and the counts agree."""
    _idea_id, content_id = _due_content()
    monkeypatch.setenv("SCHEDULER_MODE", "live")

    view = scheduler.schedule_view(datetime.now(UTC), check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)

    assert row["state"] == "ready"
    assert row["state_reason"] is None
    assert row["actionable"] is True
    assert view["counts"]["actionable"] == 1
    assert scheduler.select_next(view)["content_id"] == content_id


def test_link_window_scope_idea_ignores_another_ideas_link(db, monkeypatch):
    """Scoping the link window to an idea lets another idea reuse the link."""
    link = "https://example.test/shared"
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,linkedin")
    monkeypatch.setenv("SCHEDULER_MODE", "live")
    other_idea, other_content = _due_content("mastodon", link_url=link)
    db.execute(
        "INSERT INTO post_history "
        "(idea_id, platform, status, published_url, last_posted_at, content_id) "
        "VALUES (?, 'mastodon', 'published', ?, ?, ?)",
        (
            other_idea,
            "https://example.test/@operator/1",
            (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
            other_content,
        ),
    )
    db.commit()
    _target_idea, target_content = _due_content("linkedin", link_url=link)

    monkeypatch.setenv("SCHED_LINK_WINDOW_SCOPE", "global")
    global_view = scheduler.schedule_view(datetime.now(UTC), check_session=False)
    global_row = next(
        row for row in global_view["rows"] if row["content_id"] == target_content
    )
    assert "link used within the window" in global_row["blocks"]

    monkeypatch.setenv("SCHED_LINK_WINDOW_SCOPE", "idea")
    scoped_view = scheduler.schedule_view(datetime.now(UTC), check_session=False)
    scoped_row = next(
        row for row in scoped_view["rows"] if row["content_id"] == target_content
    )
    assert "link used within the window" not in scoped_row["blocks"]
    assert scoped_row["actionable"] is True


def test_schedule_view_blocks_everything_when_live_publishing_is_disabled(
    db, monkeypatch
):
    """A live scheduler with PUBLISH_ENABLED=false cannot publish any row."""
    _idea_id, content_id = _due_content(session=False)
    monkeypatch.setenv("SCHEDULER_MODE", "live")
    monkeypatch.setenv("PUBLISH_ENABLED", "false")

    view = scheduler.schedule_view(datetime.now(UTC), check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)

    expected = "publishing is disabled (PUBLISH_ENABLED=false)"
    assert row["blocked_reason"] == expected
    assert scheduler.select_next(view) is None


async def test_live_tick_publishes_the_due_content_once(db):
    _idea_id, content_id = _due_content()
    calls: list[tuple[str, str]] = []

    async def publisher(cid: str, trigger: str) -> dict:
        calls.append((cid, trigger))
        return {"outcome": "published"}

    selected = await scheduler.run_tick(
        mode="live", now=datetime.now(UTC), publisher=publisher
    )

    assert selected is not None
    assert selected["content_id"] == content_id
    assert calls == [(content_id, "scheduler")]


async def test_live_tick_does_nothing_when_publishing_is_disabled(db, monkeypatch):
    _idea_id, _content_id = _due_content()
    monkeypatch.setenv("PUBLISH_ENABLED", "false")

    async def forbidden(*_args):
        raise AssertionError("disabled publishing must not call the publisher")

    assert (
        await scheduler.run_tick(
            mode="live", now=datetime.now(UTC), publisher=forbidden
        )
        is None
    )


async def test_live_tick_skips_a_compose_only_platform(db, monkeypatch):
    _idea_id, _content_id = _due_content()
    monkeypatch.setenv("PUBLISH_PLATFORMS", "linkedin")

    async def forbidden(*_args):
        raise AssertionError("compose-only platforms must not publish")

    assert (
        await scheduler.run_tick(
            mode="live", now=datetime.now(UTC), publisher=forbidden
        )
        is None
    )


async def test_three_failures_today_pause_the_content_and_halt_its_platform(db):
    _idea_id, content_id = _due_content()
    for _ in range(3):
        attempt = claim_content_for_publish(content_id)
        assert attempt is not None
        finish_publish_attempt(attempt, content_id, FAILED, error="boom")

    async def failing(*_args) -> dict:
        return {"outcome": FAILED}

    await scheduler.run_tick(mode="live", now=datetime.now(UTC), publisher=failing)

    content = get_content(content_id)
    assert content is not None and content["paused_at"] is not None
    assert platform_halts() == {"mastodon": "content failed three times today"}
    assert runtime_flag("halt") is None  # other platforms keep publishing (D6)


def test_daily_platform_cap_blocks_a_due_approved_content(db, monkeypatch):
    """Three publishes in 24 h exhaust mastodon's cap for the rest of the day."""
    idea_id, content_id = _due_content(session=False)
    monkeypatch.setenv("SCHED_PLATFORM_CAPS", '{"mastodon": 3}')
    now = datetime.now(UTC)
    conn = get_pool()
    for minutes in (1, 2, 3):
        conn.execute(
            "INSERT INTO post_history "
            "(idea_id, platform, status, last_posted_at) "
            "VALUES (?, 'mastodon', ?, ?)",
            (
                idea_id,
                PUBLISHED,
                (now - timedelta(minutes=minutes)).isoformat(),
            ),
        )
    conn.commit()

    view = scheduler.schedule_view(now, check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)

    assert row["blocked_reason"] == "daily cap reached (3/3)"
    assert scheduler.select_next(view) is None


def test_platform_minimum_gap_blocks_a_due_approved_content(db, monkeypatch):
    """A publish 30 min ago keeps the same platform inside its 90 min gap."""
    idea_id, content_id = _due_content(session=False)
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "90")
    now = datetime.now(UTC)
    conn = get_pool()
    conn.execute(
        "INSERT INTO post_history "
        "(idea_id, platform, status, last_posted_at) "
        "VALUES (?, 'mastodon', ?, ?)",
        (idea_id, PUBLISHED, (now - timedelta(minutes=30)).isoformat()),
    )
    conn.commit()

    view = scheduler.schedule_view(now, check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)

    assert row["blocked_reason"] == "platform minimum gap"
    assert scheduler.select_next(view) is None


def test_global_minimum_gap_blocks_across_platforms(db, monkeypatch):
    """A publish on another platform 5 min ago still holds the global gap."""
    idea_id, content_id = _due_content(session=False)
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "15")
    now = datetime.now(UTC)
    conn = get_pool()
    conn.execute(
        "INSERT INTO post_history "
        "(idea_id, platform, status, last_posted_at) "
        "VALUES (?, 'linkedin', ?, ?)",
        (idea_id, PUBLISHED, (now - timedelta(minutes=5)).isoformat()),
    )
    conn.commit()

    view = scheduler.schedule_view(now, check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)

    assert row["blocked_reason"] == "global minimum gap"
    assert scheduler.select_next(view) is None


def test_link_used_within_the_window_blocks_the_other_content(db, monkeypatch):
    """A fresh publish of a shared idea link blocks the other platform's draft."""
    monkeypatch.setenv("SCHED_LINK_WINDOW_HOURS", "72")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,linkedin")
    shared = "https://example.test/shared"
    source_idea, source_content = _due_content(
        "mastodon", session=False, link_url=shared
    )
    _target_idea, target_content = _due_content(
        "linkedin", session=False, link_url=shared
    )
    now = datetime.now(UTC)
    conn = get_pool()
    conn.execute(
        "INSERT INTO post_history "
        "(idea_id, platform, status, content_id, last_posted_at) "
        "VALUES (?, 'mastodon', ?, ?, ?)",
        (
            source_idea,
            PUBLISHED,
            source_content,
            (now - timedelta(hours=1)).isoformat(),
        ),
    )
    conn.commit()

    view = scheduler.schedule_view(now, check_session=False)
    target = next(row for row in view["rows"] if row["content_id"] == target_content)

    assert target["blocked_reason"] == "link used within the window"
    assert scheduler.select_next(view) is None


async def test_interrupted_attempt_halts_the_tick_without_publishing(db):
    """A claim older than the longest publish is stale: it halts, never publishes."""
    idea_id, content_id = _due_content()
    conn = get_pool()
    conn.execute(
        "INSERT INTO post_history "
        "(idea_id, platform, status, content_id, created_at) "
        "VALUES (?, 'mastodon', ?, ?, datetime('now', ?))",
        (
            idea_id,
            ATTEMPTING,
            content_id,
            f"-{STALE_ATTEMPT_MINUTES + 1} minutes",
        ),
    )
    conn.commit()

    async def forbidden(*_args):
        raise AssertionError("an interrupted attempt must not publish")

    selected = await scheduler.run_tick(
        mode="live", now=datetime.now(UTC), publisher=forbidden
    )

    assert selected is None
    assert platform_halts() == {
        "mastodon": "an interrupted publish attempt needs review"
    }
    status = db.execute(
        "SELECT status FROM post_history WHERE content_id = ?", (content_id,)
    ).fetchone()[0]
    assert status == NEEDS_REVIEW


@pytest.mark.parametrize("mode", ["dry", "live"])
async def test_run_scheduler_passes_no_health_map_to_the_tick(db, monkeypatch, mode):
    """The tick reads the one session truth; no loop synthesizes a health map."""
    captured: dict = {}

    class _LoopStopped(Exception):
        pass

    async def fake_tick(**kwargs):
        captured.update(kwargs)

    async def stop_sleep(_seconds):
        raise _LoopStopped

    monkeypatch.setattr(scheduler.loop, "run_tick", fake_tick)
    monkeypatch.setattr(scheduler.loop.asyncio, "sleep", stop_sleep)

    with pytest.raises(_LoopStopped):
        await scheduler.run_scheduler(mode=mode)

    assert captured["mode"] == mode
    assert captured.get("health") is None


def test_posts_endpoint_returns_history_newest_first(client, db):
    """GET /api/ideas/{id}/posts still exposes recorded attempts, newest first."""
    idea_id = store_idea("topic", "Base content.", ["mastodon"])
    db.execute(
        "INSERT INTO post_history (idea_id, platform, status, published_url) "
        "VALUES (?, 'mastodon', ?, 'https://example.test/ok')",
        (idea_id, POSTED),
    )
    db.execute(
        "INSERT INTO post_history (idea_id, platform, status, error_log) "
        "VALUES (?, 'mastodon', ?, 'later failure')",
        (idea_id, FAILED),
    )
    db.commit()

    response = client.get(f"/api/ideas/{idea_id}/posts")

    assert response.status_code == 200
    body = response.json()
    assert body["idea_id"] == idea_id
    posts = body["posts"]
    assert [post["status"] for post in posts] == [FAILED, POSTED]
    assert posts[0]["error_log"] == "later failure"
    assert posts[1]["published_url"] == "https://example.test/ok"


def test_posts_endpoint_returns_404_for_unknown_idea(client, db):
    """An idea that does not exist yields 404, not an empty history."""
    response = client.get("/api/ideas/missing-idea/posts")

    assert response.status_code == 404


# Plan §4.3 sample: the large platforms carry 28 approved contents each and the
# default idea cooldown is 168 h, so base = 7 days and stretch = 28 / 10 = 2.8.
SAMPLE_POOL_SIZE = 28


def _sample_content(**overrides) -> dict:
    content = {
        "id": "content-1",
        "cooldown_hours": 168.0,
        "published_count": 0,
        "last_published_at": None,
        "pool_size": SAMPLE_POOL_SIZE,
    }
    content.update(overrides)
    return content


@pytest.mark.parametrize(
    ("published_count", "expected_days"),
    [
        (0, 19.6),
        (1, 19.6),
        (2, 39.2),
        (3, 78.4),
        (4, 112.0),
        (5, 112.0),
        (9, 112.0),
    ],
    ids=[
        "never-published",
        "first-repeat",
        "second-repeat",
        "third-repeat",
        "fourth-repeat",
        "fifth-repeat",
        "ninth-repeat",
    ],
)
def test_repeat_interval_doubles_until_the_interval_cap(
    monkeypatch, published_count, expected_days
):
    """The first repeat is one backoff step, then doubles and caps at 112 d."""
    monkeypatch.setenv("SCHED_SOFT_POOL", "10")
    monkeypatch.setenv("SCHED_MAX_INTERVAL_DAYS", "112")

    interval = scheduler.repeat_interval_days(
        _sample_content(published_count=published_count), SAMPLE_POOL_SIZE
    )

    assert interval == pytest.approx(expected_days)


def test_never_published_content_is_due_and_first_repeat_waits_19_6_days(
    monkeypatch,
):
    """A fresh content posts now; after one post the next is 19.6 d (± jitter) out."""
    monkeypatch.setenv("SCHED_SOFT_POOL", "10")
    monkeypatch.setenv("SCHED_MAX_INTERVAL_DAYS", "112")
    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)

    assert scheduler.next_due(_sample_content(), now) == now

    early = _sample_content(
        published_count=1,
        last_published_at=(now - timedelta(days=19.5)).isoformat(),
    )
    late = _sample_content(
        published_count=1,
        last_published_at=(now - timedelta(days=19.7)).isoformat(),
    )
    assert scheduler.next_due(early, now) > now
    assert scheduler.next_due(late, now) < now


def test_schedule_snapshot_keeps_publishes_inside_a_window_wider_than_72h(
    db, monkeypatch
):
    """A 96 h-old publish is visible only when the configured window exceeds 72 h."""
    idea_id = store_idea("topic", "Base content.", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft body.")["id"]
    approve_content(content_id)
    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    db.execute(
        "INSERT INTO post_history "
        "(idea_id, platform, status, content_id, last_posted_at) "
        "VALUES (?, 'mastodon', ?, ?, ?)",
        (idea_id, PUBLISHED, content_id, (now - timedelta(hours=96)).isoformat()),
    )
    db.commit()

    monkeypatch.setenv("SCHED_LINK_WINDOW_HOURS", "120")
    wide = schedule_snapshot(now)
    assert [row["content_id"] for row in wide["publishes"]] == [content_id]

    monkeypatch.setenv("SCHED_LINK_WINDOW_HOURS", "72")
    narrow = schedule_snapshot(now)
    assert narrow["publishes"] == []


def _publish_at(db, idea_id: str, content_id: str, at: datetime) -> None:
    db.execute(
        "INSERT INTO post_history "
        "(idea_id, platform, status, content_id, last_posted_at) "
        "VALUES (?, 'mastodon', ?, ?, ?)",
        (idea_id, PUBLISHED, content_id, at.isoformat()),
    )
    db.commit()


def test_schedule_view_uses_the_idea_cooldown_for_repeat_due(db):
    """A 24 h cooldown makes the fresh rewrite due two days after the spent one."""
    idea_id = store_idea("topic", "Base content.", ["mastodon"], cooldown_hours=24)
    spent_id = save_content(idea_id, "mastodon", "Draft body.")["id"]
    approve_content(spent_id)
    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    last_published = now - timedelta(days=2)
    _publish_at(db, idea_id, spent_id, last_published)
    content_id = save_content(idea_id, "mastodon", "A fresh rewrite.")["id"]
    approve_content(content_id)

    view = scheduler.schedule_view(now, check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)

    assert "repeat not due" not in row["blocks"]
    assert row["eligible"] is True
    expected = last_published + timedelta(days=1)
    assert abs(datetime.fromisoformat(row["next_due"]) - expected) <= timedelta(
        minutes=20
    )


def test_a_published_variant_is_spent_and_never_selected_again(db):
    """D3 (P3.3): the same text never posts twice, however long ago it went out."""
    idea_id = store_idea("topic", "Base content.", ["mastodon"], cooldown_hours=24)
    content_id = save_content(idea_id, "mastodon", "Draft body.")["id"]
    approve_content(content_id)
    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    _publish_at(db, idea_id, content_id, now - timedelta(days=60))

    view = scheduler.schedule_view(now, check_session=False)
    (row,) = [r for r in view["rows"] if r["content_id"] == content_id]

    assert row["eligible"] is False
    assert row["blocks"][0] == scheduler.SPENT_REASON
    assert row["content_state"] == "published"
    assert "fresh rewrite" in row["next_action"]
    assert scheduler.select_next(view) is None


def test_a_fresh_rewrite_waits_out_the_cadence_its_spent_predecessor_started(db):
    """Repeats are paced per idea and platform, not per variant."""
    idea_id = store_idea("topic", "Base content.", ["mastodon"], cooldown_hours=72)
    spent_id = save_content(idea_id, "mastodon", "Draft body.")["id"]
    approve_content(spent_id)
    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    _publish_at(db, idea_id, spent_id, now - timedelta(hours=24))
    content_id = save_content(idea_id, "mastodon", "A fresh rewrite.")["id"]
    approve_content(content_id)

    view = scheduler.schedule_view(now, check_session=False)
    (row,) = [r for r in view["rows"] if r["content_id"] == content_id]

    assert "repeat not due" in row["blocks"]
    assert row["content_state"] == "approved"


def test_an_archived_idea_leaves_the_queue(db):
    idea_id = store_idea("topic", "Base content.", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft body.")["id"]
    approve_content(content_id)
    archive_idea(idea_id)

    view = scheduler.schedule_view(check_session=False)

    assert content_id not in {row["content_id"] for row in view["rows"]}


def test_partial_platform_caps_merge_over_the_built_in_defaults(monkeypatch):
    """Overriding one platform must not drop the built-in caps for the rest."""
    monkeypatch.setenv("SCHED_PLATFORM_CAPS", '{"x": 2}')

    caps = settings.sched_platform_caps

    assert caps["x"] == 2
    assert caps["mastodon"] == 4
