"""Irregular posting times (v0.60.0): never on the dot, and the same everywhere."""

from datetime import UTC, datetime, timedelta

import pytest

from autonomedia import forecast, scheduler
from autonomedia.core import windows
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    get_pool,
    init_db,
    save_content,
    store_idea,
)
from autonomedia.scheduler import timing

HOURS = "09:00-11:00, 15:00-17:00"
OPENS = datetime(2027, 1, 4, 7, 0, tzinfo=UTC)  # 09:00 in Athens
CLOSES = OPENS + timedelta(hours=2)
SPREAD = timedelta(minutes=40)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("POSTING_WINDOWS", HOURS)
    monkeypatch.setenv("SCHED_SPREAD_MINUTES", "40")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    init_db()
    registry.save({"timezone": "Europe/Athens"})


def approved(n: int, platform: str) -> str:
    idea_id = store_idea(f"Idea {n}", "Base.", [platform])
    content_id = save_content(idea_id, platform, f"Draft {n}.")["id"]
    approve_content(content_id)
    return content_id


def row(content_id: str, now: datetime) -> dict:
    view = scheduler.schedule_view(now, check_session=False)
    return next(r for r in view["rows"] if r["content_id"] == content_id)


def posted(content_id: str, at: datetime) -> None:
    conn = get_pool()
    conn.execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "last_posted_at) SELECT idea_id, platform, 'published', id, ? "
        "FROM contents WHERE id = ?",
        (at.isoformat(), content_id),
    )
    conn.commit()


# --- the amounts -------------------------------------------------------------
def test_starts_differ_by_day_and_platform_and_stay_inside_the_spread():
    starts = {
        (day, platform): timing.starts_at(
            platform,
            OPENS + timedelta(days=day),
            CLOSES + timedelta(days=day),
            SPREAD,
        )
        - (OPENS + timedelta(days=day))
        for day in range(60)
        for platform in ("mastodon", "bluesky", "linkedin")
    }
    assert all(timing.FIRST_MINUTE <= late < SPREAD for late in starts.values())
    assert len(set(starts.values())) > 150
    assert min(starts.values()) < timedelta(minutes=5)
    assert max(starts.values()) > timedelta(minutes=35)


def test_a_short_window_keeps_half_of_itself():
    closes = OPENS + timedelta(minutes=20)
    late = [
        timing.starts_at(f"p{n}", OPENS, closes, SPREAD) - OPENS for n in range(200)
    ]
    assert max(late) <= timedelta(minutes=10)


def test_zero_means_on_the_dot():
    none = timedelta(0)
    assert timing.starts_at("x", OPENS, CLOSES, none) == OPENS
    gap = timedelta(minutes=15)
    assert timing.pause_after(OPENS, gap, none) == gap


def test_a_pause_is_never_shorter_than_its_minimum_and_at_most_doubles():
    gap = timedelta(minutes=15)
    pauses = {
        timing.pause_after(OPENS + timedelta(seconds=n), gap, SPREAD)
        for n in range(300)
    }
    assert min(pauses) >= gap and max(pauses) < 2 * gap
    assert len(pauses) > 100


# --- the queue ---------------------------------------------------------------
def test_the_queue_names_the_minute_before_and_in_the_window(db):
    content_id = approved(1, "mastodon")
    start = timing.starts_at("mastodon", OPENS, CLOSES, SPREAD)

    early = row(content_id, OPENS - timedelta(hours=1))
    assert early["blocks"] == [scheduler.WINDOW_REASON]
    assert early["next_due"] == start.isoformat()

    opened = row(content_id, start - timedelta(seconds=1))
    assert opened["blocks"] == [scheduler.START_REASON]
    assert opened["state"] == "waiting"
    assert opened["next_due"] == start.isoformat()

    assert row(content_id, start)["eligible"] is True


def test_the_next_post_waits_an_irregular_pause(db):
    first, second = approved(1, "mastodon"), approved(2, "bluesky")
    at = OPENS + timedelta(minutes=50)
    posted(first, at)
    until = at + timing.pause_after(at, timedelta(minutes=15), SPREAD)

    waits = row(second, until - timedelta(seconds=1))
    assert waits["blocks"] == ["global minimum gap"]
    assert waits["next_due"] == until.isoformat()
    assert row(second, until)["eligible"] is True


def test_a_set_time_is_kept_to_the_minute(db):
    content_id = approved(1, "mastodon")
    conn = get_pool()
    conn.execute(
        "UPDATE contents SET pinned_at = ? WHERE id = ?",
        (OPENS.isoformat(), content_id),
    )
    conn.commit()
    assert row(content_id, OPENS)["eligible"] is True


def test_a_late_minute_does_not_push_the_next_repeat(db):
    """Posted late in the day's start, a daily idea is free again at the next."""
    content_id = approved(1, "mastodon")
    conn = get_pool()
    conn.execute(
        "UPDATE ideas SET kind = 'recurring', max_gap_days = 45, cooldown_hours = 168"
    )
    conn.commit()
    idea_id = conn.execute("SELECT idea_id FROM contents").fetchone()[0]
    fresh = save_content(idea_id, "mastodon", "New words.", new_line=True)["id"]
    approve_content(fresh)
    late = OPENS - timedelta(days=7) + SPREAD
    posted(content_id, late)
    due = datetime.fromisoformat(row(fresh, OPENS - timedelta(days=2))["next_due"])
    latest = late + timedelta(days=7) + timedelta(seconds=scheduler.JITTER_MAX_SECONDS)
    assert due <= max(
        latest - SPREAD, timing.starts_at("mastodon", OPENS, CLOSES, SPREAD)
    )


def test_a_pair_close_to_its_longest_gap_does_not_wait(db):
    content_id = approved(1, "mastodon")
    conn = get_pool()
    conn.execute("UPDATE ideas SET kind = 'recurring', max_gap_days = 30")
    conn.execute("UPDATE ideas SET cooldown_hours = 24")
    conn.commit()
    posted(content_id, OPENS - timedelta(days=29))
    idea_id = conn.execute("SELECT idea_id FROM contents").fetchone()[0]
    fresh = save_content(idea_id, "mastodon", "New words.", new_line=True)["id"]
    approve_content(fresh)
    assert row(fresh, OPENS)["eligible"] is True


def test_no_windows_means_no_late_start(db, monkeypatch):
    monkeypatch.setenv("POSTING_WINDOWS", windows.canonical("any"))
    assert row(approved(1, "mastodon"), OPENS)["eligible"] is True


def test_an_operator_publishing_by_hand_need_not_wait(db):
    from autonomedia.publish.preflight import _ignore_manual_blocks

    assert _ignore_manual_blocks(scheduler.START_REASON)


def test_the_forecast_names_the_minute_the_scheduler_uses(db, monkeypatch):
    view = scheduler.schedule_view
    monkeypatch.setattr(
        scheduler,
        "schedule_view",
        lambda now, **kwargs: view(now, **{**kwargs, "check_session": False}),
    )
    approved(1, "mastodon")
    (pick,) = forecast.simulate(OPENS - timedelta(minutes=8), 1)
    start = timing.starts_at("mastodon", OPENS, CLOSES, SPREAD)
    assert pick["at"] == start.isoformat()


def test_a_busy_platform_starts_on_the_dot():
    assert timing.calm_day(0.4, cap=1, windows=2)
    assert not timing.calm_day(0.6, cap=1, windows=2)
    assert timing.calm_day(1.0, cap=4, windows=2)
    assert not timing.calm_day(1.1, cap=None, windows=2)


def test_irregular_times_cost_a_small_library_no_post(db, monkeypatch):
    """Twelve ideas on three platforms: as many posts as on the dot."""
    platforms = ["mastodon", "bluesky", "linkedin"]
    monkeypatch.setenv("PUBLISH_PLATFORMS", ",".join(platforms))
    for n in range(12):
        idea_id = store_idea(f"Idea {n}", "Base.", platforms)
        for platform in platforms:
            draft = save_content(idea_id, platform, f"Draft {n} for {platform}.")
            approve_content(draft["id"])
    conn = get_pool()
    conn.execute(
        "UPDATE ideas SET kind = 'recurring', cooldown_hours = 672, max_gap_days = 45"
    )
    conn.commit()
    view = scheduler.schedule_view
    monkeypatch.setattr(
        scheduler,
        "schedule_view",
        lambda now, **kwargs: view(now, **{**kwargs, "check_session": False}),
    )

    def posts() -> list[datetime]:
        picks = forecast.simulate(OPENS - timedelta(hours=1), 14)
        ideas = [pick["idea_id"] for pick in picks]
        assert all(a != b for a, b in zip(ideas, ideas[1:], strict=False))
        conn.execute("DELETE FROM post_history")
        conn.commit()
        return [datetime.fromisoformat(pick["at"]) for pick in picks]

    irregular = posts()
    monkeypatch.setenv("SCHED_SPREAD_MINUTES", "0")
    on_the_dot = posts()

    assert len(irregular) == len(on_the_dot) > 14
    assert all(at.minute % 15 == 0 for at in on_the_dot)
    assert len({(at.minute, at.second) for at in irregular}) > len(irregular) * 0.8


def test_a_gap_of_zero_is_no_gap_when_the_clock_goes_back(db, monkeypatch):
    monkeypatch.setenv("SCHED_SPREAD_MINUTES", "0")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    first, second = approved(1, "mastodon"), approved(2, "mastodon")
    posted(first, OPENS + timedelta(seconds=1))
    assert row(second, OPENS)["eligible"] is True
