"""P5.2: who posts next. Overdue recurring first, then seeded turn-taking.

* A recurring idea × platform past its longest gap (or never shown) is
  overdue; the most overdue goes first, never shown before all.
* Otherwise the platform that posted longest ago goes first, and inside it
  ideas follow the day's seeded shuffle (seed = local date and platform),
  reproducible for the day and logged with each decision.
* Ranking only orders what caps, gaps and windows already allow.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from autonomedia import scheduler
from autonomedia.browser.session import write_session
from autonomedia.core import events
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    approve_content,
    close_connection,
    get_pool,
    init_db,
    save_content,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING

NOW = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "priority.db"))
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_PLATFORM_CAPS", '{"mastodon": 50, "bluesky": 50}')
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    init_db()
    try:
        yield
    finally:
        close_connection()


def approved(platform: str = "mastodon", *, kind: str = "one_shot", topic="T") -> str:
    # No repeat cooldown: these tests are about order, not pacing.
    idea_id = store_idea(topic, "Base.", [platform], kind=kind, cooldown_hours=0)
    content_id = save_content(idea_id, platform, f"Draft {topic}.")["id"]
    approve_content(content_id)
    return content_id


def posted(content_id: str, days_ago: float) -> None:
    """A published earlier variant of the same pair, ``days_ago``."""
    row = (
        get_pool()
        .execute("SELECT idea_id, platform FROM contents WHERE id = ?", (content_id,))
        .fetchone()
    )
    old = save_content(row["idea_id"], row["platform"], "Older.", new_line=True)["id"]
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "last_posted_at) VALUES (?, ?, 'published', ?, ?)",
        (
            row["idea_id"],
            row["platform"],
            old,
            (NOW - timedelta(days=days_ago)).isoformat(),
        ),
    )
    get_pool().commit()


def order(now: datetime = NOW) -> list[str]:
    view = scheduler.schedule_view(now, check_session=False)
    return [row["content_id"] for row in view["rows"] if row["rank"]]


# --- overdue -----------------------------------------------------------------------
def test_overdue_days_follow_the_longest_gap():
    base = {"idea_kind": RECURRING, "max_gap_days": None}
    assert scheduler.overdue_days({**base, "pair_last_published_at": None}, NOW) == (
        float("inf")
    )
    last = (NOW - timedelta(days=40)).isoformat()
    assert scheduler.overdue_days({**base, "pair_last_published_at": last}, NOW) == 10
    recent = (NOW - timedelta(days=20)).isoformat()
    assert (
        scheduler.overdue_days({**base, "pair_last_published_at": recent}, NOW) is None
    )
    own = {**base, "max_gap_days": 7, "pair_last_published_at": recent}
    assert scheduler.overdue_days(own, NOW) == 13
    one_shot = {"idea_kind": "one_shot", "pair_last_published_at": None}
    assert scheduler.overdue_days(one_shot, NOW) is None


def test_overdue_recurring_goes_first_most_overdue_first(db):
    plain = approved(topic="plain")
    late = approved(kind=RECURRING, topic="late")
    posted(late, 35)  # 5 days overdue
    later = approved(kind=RECURRING, topic="later")
    posted(later, 50)  # 20 days overdue
    fine = approved(kind=RECURRING, topic="fine")
    posted(fine, 3)  # within its gap
    never = approved(kind=RECURRING, topic="never")

    ranked = order()

    assert ranked[:3] == [never, later, late]
    assert set(ranked[3:]) == {plain, fine}


def test_overdue_never_jumps_a_cap(db):
    capped = approved(kind=RECURRING, topic="capped")
    registry.save({"sched_platform_caps": {"mastodon": 0}})
    view = scheduler.schedule_view(NOW, check_session=False)
    (row,) = [r for r in view["rows"] if r["content_id"] == capped]
    assert row["overdue_days"] == "never shown"
    assert row["rank"] is None and scheduler.select_next(view) is None


# --- turn-taking -------------------------------------------------------------------
def test_the_platform_that_posted_longest_ago_takes_the_turn(db):
    busy = approved("mastodon", topic="busy")
    posted(busy, 0.1)  # mastodon posted two hours ago
    quiet = approved("bluesky", topic="quiet")
    posted(quiet, 2)  # bluesky two days ago
    assert order() == [quiet, busy]


def test_the_seeded_shuffle_is_stable_for_a_day_and_changes_with_it(db):
    ids = [approved(topic=f"idea {n}") for n in range(8)]
    today = order()
    assert sorted(today) == sorted(ids)
    assert order(NOW + timedelta(hours=1)) == today  # same local day, same order
    days = {tuple(order(NOW + timedelta(days=d))) for d in range(1, 6)}
    assert len(days) > 1  # a new day, a new turn order

    # The order is the logged seed's: anyone can reproduce it.
    seed = scheduler.turn_seed("2026-12-17", "mastodon")
    expected = sorted(ids, key=lambda cid: scheduler._turn_key(seed, cid))
    assert today == expected


# --- surfaces ----------------------------------------------------------------------
async def test_a_decision_logs_rank_overdue_and_seed(db):
    never = approved(kind=RECURRING, topic="never")
    selected = await scheduler.run_tick(mode="dry", now=NOW, health={"mastodon": True})
    assert selected is not None and selected["content_id"] == never
    data = events.latest("scheduler.decision")["data"]
    assert data["rank"] == 1
    assert data["overdue_days"] == "never shown"
    assert data["turn_seed"] == "2026-12-17:mastodon"


def test_the_view_stays_valid_json_with_a_never_shown_pair(db):
    approved(kind=RECURRING)
    view = scheduler.schedule_view(NOW, check_session=False)
    json.dumps(view, allow_nan=False)  # no inf leaks into the API


def test_the_cli_prints_rank_and_overdue(db, capsys, monkeypatch):
    from autonomedia.cli import main as cli_main
    from autonomedia.cli.main import main

    # main() reads the operator's .env into the environment; keep it out.
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    # Signed in through this test's own profile, never the operator's.
    write_session(settings.profile_dir("mastodon"), "@operator")
    approved(kind=RECURRING)
    main(["schedule"])
    assert "#1 (owes first post)" in capsys.readouterr().out


# --- cadence fixes the 30-day simulation found (P5.3) ------------------------------
def test_a_recurring_cadence_never_outruns_its_longest_gap(monkeypatch):
    monkeypatch.setenv("SCHED_MAX_INTERVAL_DAYS", "112")
    content = {
        "cooldown_hours": 168.0,
        "published_count": 3,  # doubling would give 4 × 7 × 2.8 = 78 days
        "idea_kind": RECURRING,
        "max_gap_days": None,
    }
    assert scheduler.repeat_interval_days(content, 28) == 30 - 3
    assert scheduler.repeat_interval_days({**content, "max_gap_days": 4}, 28) == 2
    one_shot = {**content, "idea_kind": "one_shot"}
    assert scheduler.repeat_interval_days(one_shot, 28) > 30


def test_the_pool_counts_ideas_not_their_variants(db, monkeypatch):
    """Twelve approved variants of one idea are one idea in rotation."""
    monkeypatch.setenv("SCHED_SOFT_POOL", "10")
    idea_id = store_idea("One idea", "Base.", ["mastodon"], cooldown_hours=168)
    ids = [
        save_content(idea_id, "mastodon", f"V{n}.", new_line=True)["id"]
        for n in range(12)
    ]
    for content_id in ids:
        approve_content(content_id)
    posted(ids[0], 1)  # one variant went out a day ago

    view = scheduler.schedule_view(NOW, check_session=False)
    row = next(r for r in view["rows"] if r["content_id"] == ids[1])

    last = NOW - timedelta(days=1)
    due = datetime.fromisoformat(row["next_due"])
    # Pool 1 (no stretch): the base week. Counting rows (13) would stretch it
    # to 9.1 days.
    assert abs(due - (last + timedelta(days=7))) <= timedelta(
        seconds=scheduler.JITTER_MAX_SECONDS
    )


def test_a_pair_close_to_its_gap_goes_before_the_shuffle(db):
    """A busy platform must not leave a nearly late pair to the lottery."""
    far = [approved(kind=RECURRING, topic=f"Far {n}") for n in range(6)]
    for content_id in far:
        posted(content_id, days_ago=5)
    close = approved(kind=RECURRING, topic="Close")
    posted(close, days_ago=28)  # 2 days left of 30
    closer = approved(kind=RECURRING, topic="Closer")
    posted(closer, days_ago=29)  # 1 day left

    ranked = order()

    assert ranked[:2] == [closer, close]  # least time left first
    view = scheduler.schedule_view(NOW, check_session=False)
    slack = {row["content_id"]: row["slack_days"] for row in view["rows"]}
    assert slack[closer] == pytest.approx(1.0)
    assert slack[far[0]] == pytest.approx(25.0)


def test_a_late_pair_holds_its_link_on_the_other_platforms(db):
    """The idea's other platforms wait, so the shared link window cannot
    keep the late pair blocked past its promise."""
    idea_id = store_idea(
        "Ref", "Base.", ["mastodon", "bluesky"], kind=RECURRING, cooldown_hours=0
    )
    get_pool().execute(
        "UPDATE ideas SET link_url = 'https://example.com/r' WHERE id = ?", (idea_id,)
    )
    get_pool().commit()
    late = save_content(idea_id, "mastodon", "Mastodon draft.")["id"]
    other = save_content(idea_id, "bluesky", "Bluesky draft.")["id"]
    approve_content(late)
    approve_content(other)
    posted(late, days_ago=28)

    rows = {
        row["content_id"]: row
        for row in scheduler.schedule_view(NOW, check_session=False)["rows"]
    }

    assert rows[late]["eligible"]
    assert not rows[other]["eligible"]
    assert "link held for mastodon" in rows[other]["blocked_reason"]
