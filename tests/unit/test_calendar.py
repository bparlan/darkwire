"""M40S1: posts at a set time, and the Calendar that shows them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import calendar, scheduler, timeline
from autonomedia import forecast as forecast_module
from autonomedia.actions import ActionError, registry
from autonomedia.browser.session import write_session
from autonomedia.core.config import registry as settings_registry
from autonomedia.core.config import settings
from autonomedia.core.database import (
    NotSchedulable,
    approve_content,
    close_connection,
    get_content,
    get_pool,
    init_db,
    pause_content,
    save_content,
    set_pinned_at,
    set_runtime_flag,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.scheduler import pins
from autonomedia.web.main import app

START = datetime(2027, 1, 4, 6, 0, tzinfo=UTC)  # 08:00 in Athens, a Monday
NINE = START + timedelta(hours=1)  # the first window opens
HOUR = timedelta(hours=1)


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "live.db"))
    monkeypatch.setenv("POSTING_WINDOWS", "09:00-11:00, 18:00-20:00, 23:00-01:00")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "90")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "15")
    init_db()
    settings_registry.save({"timezone": "Europe/Athens"})
    for name in ("mastodon", "bluesky"):
        write_session(settings.profile_dir(name), "@operator")
        set_runtime_flag(f"first_post:{name}", '{"url": "https://m/@o/0"}')
    monkeypatch.setenv("PUBLISH_PLATFORMS", "mastodon,bluesky")
    timeline.forget()
    timeline._last.clear()
    try:
        yield
    finally:
        close_connection()


def approved(topic: str, platform: str = "mastodon", **idea) -> str:
    idea_id = store_idea(topic, "Base.", [platform], **idea)
    content_id = str(save_content(idea_id, platform, f"Draft of {topic}.")["id"])
    approve_content(content_id)
    return content_id


def posted(content_id: str, at: datetime) -> None:
    draft = get_content(content_id)
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "last_posted_at) VALUES (?, ?, 'published', ?, ?)",
        (draft["idea_id"], draft["platform"], content_id, at.isoformat()),
    )
    get_pool().commit()


def row(content_id: str, now: datetime) -> dict:
    view = scheduler.schedule_view(now, mode="dry", check_session=False)
    return next(r for r in view["rows"] if r["content_id"] == content_id)


def next_pick(now: datetime) -> str | None:
    view = scheduler.schedule_view(now, mode="dry", check_session=False)
    picked = scheduler.select_next(view)
    return picked["content_id"] if picked else None


# --- the scheduler ----------------------------------------------------------------
def test_a_set_time_waits_then_goes_first(db):
    asked = approved("Asked")
    approved("Other", "bluesky")
    at = NINE + HOUR
    set_pinned_at(asked, at)

    before = row(asked, NINE)
    assert before["blocks"] == [pins.PIN_REASON]
    assert before["next_due"] == at.isoformat()
    assert before["pin"] == pins.AHEAD and before["state"] == "waiting"
    assert next_pick(NINE) != asked
    assert next_pick(at) == asked


def test_a_set_time_stands_above_the_rhythm_and_the_windows(db):
    idea = {"kind": RECURRING, "cooldown_hours": 24.0 * 28}
    first = approved("Weekly", **idea)
    idea_id = get_content(first)["idea_id"]
    get_pool().execute("UPDATE ideas SET link_url = 'https://e.com/a'")
    get_pool().commit()
    posted(first, START - timedelta(days=1))
    second = str(save_content(idea_id, "mastodon", "New words.", new_line=True)["id"])
    approve_content(second)
    noon = START + timedelta(hours=4)  # 12:00 in Athens: no window is open
    assert len(row(second, noon)["blocks"]) >= 3

    set_pinned_at(second, noon)
    assert row(second, noon)["blocks"] == []
    assert next_pick(noon) == second


def test_a_post_exactly_a_day_before_counts_when_room_is_kept(db):
    """The daily limit counts it at the set time, so keeping room must too."""
    settings_registry.save({"sched_platform_caps": {"mastodon": 2}})
    asked, other, before = approved("Asked"), approved("Other"), approved("Before")
    at = NINE + 24 * HOUR
    set_pinned_at(asked, at)
    posted(before, NINE)
    assert pins.KEPT_FREE_REASON in row(other, NINE + 2 * HOUR)["blocks"]
    assert row(asked, at)["eligible"]


def test_caps_gaps_and_pauses_still_hold_a_set_time(db, monkeypatch):
    asked = approved("Asked")
    posted(approved("Earlier"), NINE - timedelta(minutes=30))
    set_pinned_at(asked, NINE)
    assert row(asked, NINE)["blocks"] == ["platform minimum gap"]
    assert next_pick(NINE + HOUR) == asked  # within the grace

    monkeypatch.setenv("SCHED_PLATFORM_CAPS", "mastodon=1")
    settings_registry.save({"sched_platform_caps": {"mastodon": 1}})
    assert "daily cap reached (1/1)" in row(asked, NINE + HOUR)["blocks"]
    pause_content(asked)
    assert "content paused" in row(asked, NINE + HOUR)["blocks"]


def test_a_missed_time_lapses(db):
    asked = approved("Asked")
    set_pinned_at(asked, NINE)
    late = NINE + pins.PIN_GRACE  # 11:00: the window has just closed
    assert row(asked, late)["pin"] == pins.MISSED
    assert row(asked, late)["blocks"] == [scheduler.WINDOW_REASON]


def test_nothing_takes_the_room_a_set_time_needs(db):
    asked = approved("Asked")
    same = approved("Same platform")
    other = approved("Other platform", "bluesky")
    at = NINE + HOUR
    set_pinned_at(asked, at)

    # Within the platform's 90 minutes nothing else posts there; elsewhere only
    # the last 15 minutes are kept free.
    assert row(same, NINE)["blocks"] == [pins.KEPT_FREE_REASON]
    assert row(same, NINE)["next_due"] == at.isoformat()
    assert row(other, NINE)["blocks"] == []
    close = at - timedelta(minutes=10)
    assert row(other, close)["blocks"] == [pins.KEPT_FREE_REASON]

    pause_content(asked)  # it cannot go out: nothing is kept free for it
    assert row(same, NINE)["blocks"] == []


def test_the_last_post_of_the_day_is_kept_for_a_set_time(db):
    settings_registry.save({"sched_platform_caps": {"mastodon": 2}})
    asked, first, second = approved("Asked"), approved("First"), approved("Second")
    evening = NINE + timedelta(hours=9)
    set_pinned_at(asked, evening)
    assert row(first, NINE)["blocks"] == []
    posted(first, NINE)
    assert row(second, NINE + 2 * HOUR - timedelta(minutes=1))["blocks"] == [
        pins.KEPT_FREE_REASON
    ]


def test_a_spare_text_does_not_take_a_moved_posts_place(db):
    asked = approved("Weekly", kind=RECURRING)
    idea_id = get_content(asked)["idea_id"]
    spare = str(save_content(idea_id, "mastodon", "Spare words.", new_line=True)["id"])
    approve_content(spare)
    set_pinned_at(asked, NINE + timedelta(days=2))
    assert row(spare, NINE)["blocks"] == [pins.KEPT_FREE_REASON]


# --- setting it -------------------------------------------------------------------
def test_only_a_text_that_would_post_gets_a_time(db):
    idea_id = store_idea("Draft", "Base.", ["mastodon"])
    draft = str(save_content(idea_id, "mastodon", "Words.")["id"])
    with pytest.raises(NotSchedulable, match="approved"):
        set_pinned_at(draft, NINE)
    approve_content(draft)
    set_pinned_at(draft, NINE)

    newer = str(
        save_content(idea_id, "mastodon", "Better words.", replaces=draft)["id"]
    )
    with pytest.raises(NotSchedulable, match="newer"):
        set_pinned_at(draft, NINE)
    approve_content(newer)  # the new version keeps the time
    assert get_content(newer)["pinned_at"] == NINE.isoformat()

    posted(newer, NINE)
    with pytest.raises(NotSchedulable, match="posted"):
        set_pinned_at(newer, NINE + HOUR)
    assert set_pinned_at("nope", NINE) is None


def test_times_are_local_and_within_the_calendar(db):
    asked = approved("Asked")
    result = calendar.set_time(asked, "2027-01-05T18:30", now=START)
    assert result == {
        "content_id": asked,
        "pinned_at": "2027-01-05T16:30:00+00:00",
        "before": None,
    }
    for bad in ("tomorrow", "2027-01-04T07:00", "2027-03-01T09:00"):
        with pytest.raises(calendar.BadTime):
            calendar.set_time(asked, bad, now=START)


def test_the_route_sets_clears_and_undoes(db):
    client = TestClient(app)
    asked = approved("Asked")
    soon = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    past = "2026-01-01T09:00:00+00:00"

    assert client.post(f"/api/contents/{asked}/time", json={"at": soon}).json()[
        "pinned_at"
    ] == str(soon)
    cleared = client.post(f"/api/contents/{asked}/time", json={}).json()
    assert cleared["pinned_at"] is None and cleared["before"] == soon
    undone = client.post(
        f"/api/contents/{asked}/time", json={"at": past, "undo": True}
    ).json()
    assert undone["pinned_at"] == past
    assert (
        client.post(f"/api/contents/{asked}/time", json={"at": past}).status_code == 422
    )
    assert client.post("/api/contents/no/time", json={"at": soon}).status_code == 404


def test_the_operator_and_chat_may_set_a_time_an_agent_may_not(db):
    asked = approved("Asked")
    soon = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    change = {"content_id": asked, "at": soon}
    with pytest.raises(ActionError) as refused:
        registry.run("drafts.set_time", change, origin="agent")
    assert refused.value.code == "refused"
    assert registry.run("drafts.set_time", change, origin="chat")["pinned_at"] == soon
    cleared = registry.run(
        "drafts.clear_time", {"content_id": asked}, origin="operator"
    )
    assert cleared["pinned_at"] is None
    with pytest.raises(ActionError) as empty:
        registry.run("drafts.set_time", {**change, "at": " "}, origin="operator")
    assert empty.value.code == "invalid"


# --- the page ---------------------------------------------------------------------
async def test_the_calendar_shows_set_times_to_the_minute(db):
    asked = approved("Asked")
    moved = approved("Moved")
    evening = datetime(2027, 1, 5, 16, 10, tzinfo=UTC)  # Tuesday 18:10
    noon = datetime(2027, 1, 6, 10, 5, tzinfo=UTC)  # Wednesday 12:05, no window
    set_pinned_at(asked, evening)
    set_pinned_at(moved, noon)

    data = await _calendar_at(START)

    posts = {post["content_id"]: post for post in data["posts"]}
    assert posts[asked]["at"] == evening.isoformat()
    assert (posts[asked]["day"], posts[asked]["row"]) == ("2027-01-05", 1)
    assert posts[asked]["pinned_at"] == evening.isoformat()
    assert posts[asked]["body"] == "Draft of Asked."
    assert posts[moved]["at"] == noon.isoformat()
    assert (posts[moved]["day"], posts[moved]["row"]) == ("2027-01-06", None)
    assert data["waiting"] == [] and data["stuck"] == []
    assert data["days"][0] == "2027-01-04" and len(data["days"]) == 7
    assert [r["label"] for r in data["rows"]] == [
        "09:00–11:00",
        "18:00–20:00",
        "23:00–01:00",
    ]


async def _calendar_at(now: datetime, week: int = 0) -> dict:
    ahead = await forecast_module.forecast((week + 1) * 7, start=now)
    timeline._cache.clear()

    async def stored(_days: int, *, fresh: bool = False) -> dict:
        return ahead

    patch = pytest.MonkeyPatch()
    patch.setattr(timeline, "future", stored)
    try:
        return await calendar.payload(week, now)
    finally:
        patch.undo()


async def test_what_does_not_fit_waits_and_what_is_stopped_says_why(db):
    spent = approved("Weekly", kind=RECURRING, cooldown_hours=24.0 * 28)
    posted(spent, START - timedelta(days=1))
    idea_id = get_content(spent)["idea_id"]
    later = str(save_content(idea_id, "mastodon", "Next words.", new_line=True)["id"])
    approve_content(later)
    stopped = approved("Stopped")
    set_pinned_at(stopped, NINE)
    pause_content(stopped)

    data = await _calendar_at(START)

    assert [entry["content_id"] for entry in data["waiting"]] == [later]
    (stuck,) = data["stuck"]
    assert stuck["content_id"] == stopped and stuck["why"]
    after_midnight = datetime(2027, 1, 4, 22, 30, tzinfo=UTC)  # 00:30 on Tuesday
    night = await _calendar_at(after_midnight)
    assert night["days"][0] == "2027-01-04"  # Monday night's window is open


def _shown(week: dict) -> dict[str, str]:
    return {p["content_id"]: p["at"] for p in week["posts"] if not p["done"]}


def _slots(shown: dict[str, str]) -> dict[str, tuple[str, str]]:
    return {key: forecast_module.slot(at) for key, at in shown.items()}


@pytest.fixture
def soon(db, monkeypatch):
    """The calendar works from the real clock: windows that are always ahead."""
    settings_registry.save({"sched_platform_caps": {"mastodon": 1, "bluesky": 1}})
    for n in range(5):
        approved(f"Mast {n}")
        approved(f"Sky {n}", "bluesky")


async def test_moving_one_post_moves_no_other_without_need(soon):
    before = _shown(await calendar.payload())
    by_day = sorted(
        (at, key)
        for key, at in before.items()
        if get_content(key)["platform"] == "mastodon"
    )
    moved, taken = by_day[3][1], by_day[1][1]
    at = (datetime.fromisoformat(before[taken]) + timedelta(minutes=20)).isoformat()

    answer = await calendar.move(moved, at, before)

    after = _shown(answer)
    assert _slots(after)[moved] == _slots(before)[taken]
    # One post a day: the one that had the day has to go, and nobody else.
    assert [row["content_id"] for row in answer["displaced"]] == [taken]
    others = before.keys() - {moved, taken}
    assert {k: _slots(after).get(k) for k in others} == {
        k: _slots(before)[k] for k in others
    }

    # Only the moved post is fixed; the next move may still take any place.
    fixed = [p["content_id"] for p in answer["posts"] if p["pinned_at"]]
    assert fixed == [moved]
    free = next(k for k in others if get_content(k)["platform"] == "mastodon")
    second = await calendar.move(moved, after[free], after)
    assert free in [row["content_id"] for row in second["displaced"]]
    assert second["displaced"][0]["idea_topic"]
    back = await calendar.undo_move(second["undo"])
    assert _slots(_shown(back)) == _slots(after)

    week = await calendar.undo_move(answer["undo"])
    assert _slots(_shown(week)) == _slots(before)
    pinned = "SELECT COUNT(*) FROM contents WHERE pinned_at IS NOT NULL"
    assert get_pool().execute(pinned).fetchone()[0] == 0


async def test_two_quick_moves_both_hold(soon):
    """The second move is sent before the page knows what the first displaced."""
    before = _shown(await calendar.payload())

    def of(platform: str) -> list[str]:
        mine = [k for k in before if get_content(k)["platform"] == platform]
        return sorted(mine, key=before.__getitem__)

    mast, sky = of("mastodon"), of("bluesky")
    first_at, second_at = before[mast[1]], before[sky[1]]
    await calendar.move(mast[3], first_at, before)
    as_the_page_shows = {**before, mast[3]: first_at}
    answer = await calendar.move(sky[3], second_at, as_the_page_shows)

    after = _slots(_shown(answer))
    assert after[mast[3]] == forecast_module.slot(first_at)
    assert after[sky[3]] == forecast_module.slot(second_at)
    assert answer["stuck"] == []
    assert {p["content_id"] for p in answer["posts"] if p["pinned_at"]} == {
        mast[3],
        sky[3],
    }


def test_the_routes_move_and_undo(soon):
    client = TestClient(app)
    week = client.get("/api/calendar").json()
    shown = _shown(week)
    key = max(shown, key=shown.__getitem__)
    at = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    body = {"content_id": key, "at": at, "shown": shown}
    answer = client.post("/api/calendar/move", json=body).json()
    assert answer["undo"][0] == {"content_id": key, "at": None, "kept": False}
    undone = client.post("/api/calendar/undo", json={"times": answer["undo"]})
    assert undone.status_code == 200 and get_content(key)["pinned_at"] is None

    past = {**body, "at": "2020-01-01T10:00"}
    assert client.post("/api/calendar/move", json=past).status_code == 422
    unknown = {**body, "content_id": "nope"}
    assert client.post("/api/calendar/move", json=unknown).status_code == 404
    odd = {**body, "shown": {key: "soon"}}
    assert client.post("/api/calendar/move", json=odd).status_code == 422


async def test_the_page_opens_at_once_and_says_when_it_is_out_of_date(db):
    first = approved("First")
    await calendar.payload()
    assert (await calendar.payload(quick=True))["stale"] is False
    second = approved("Second")  # approved elsewhere: the plan is old
    quick = await calendar.payload(quick=True)
    assert quick["stale"] is True and second not in _shown(quick)
    full = await calendar.payload()
    assert full["stale"] is False and {first, second} <= _shown(full).keys()
    pause_content(first)
    assert first not in _shown(await calendar.payload(quick=True))


async def test_a_change_during_a_forecast_is_not_hidden_by_it(db, monkeypatch):
    calls = []

    async def fake(days):
        calls.append(days)
        if len(calls) == 1:
            timeline.forget()  # a time was set while this one ran
        return {"picks": []}

    monkeypatch.setattr(timeline, "forecast", fake)
    await timeline.future(7)
    await timeline.future(7)
    await timeline.future(7)
    assert calls == [7, 7]
