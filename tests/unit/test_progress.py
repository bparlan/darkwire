"""M29S2: draft origin, the setup quest line, quests and the read-only scorecard."""

from __future__ import annotations

import asyncio

import pytest

from autonomedia import actions, reserve
from autonomedia.actions import ActionError
from autonomedia.apis import InboxItem
from autonomedia.core import events, origin
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    get_pool,
    init_db,
    reject_content,
    save_content,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.engagement import store as engagement_store
from autonomedia.progress import ladder, quests, scorecard


@pytest.fixture(autouse=True)
def _db():
    init_db()


def _origin_of(content_id: str) -> str | None:
    row = (
        get_pool()
        .execute("SELECT origin FROM contents WHERE id = ?", (content_id,))
        .fetchone()
    )
    return row["origin"]


# --- origin -----------------------------------------------------------------------
def test_a_plain_save_is_the_operator():
    idea = store_idea("t", "body", ["mastodon"])
    assert _origin_of(save_content(idea, "mastodon", "b")["id"]) == "operator"


def test_drafts_generated_by_an_agent_record_agent():
    idea = actions.run(
        "ideas.create",
        {"topic": "From an agent", "content": "Body.", "platforms": ["mastodon"]},
        origin="agent",
    )["idea"]["id"]

    actions.run("drafts.generate", {"idea_ids": [idea]}, origin="agent")

    rows = (
        get_pool()
        .execute("SELECT origin FROM contents WHERE idea_id = ?", (idea,))
        .fetchall()
    )
    assert [row["origin"] for row in rows] == ["agent"]
    assert origin.current() == "operator"  # restored after the action


def test_reserve_rewrites_record_reserve(monkeypatch):
    idea = store_idea("t", "body", ["mastodon"])
    seen: list[str] = []

    async def fake(job):
        content = await asyncio.to_thread(save_content, idea, "mastodon", "v")
        seen.append(content["id"])
        return {}

    monkeypatch.setattr(reserve, "_handle", fake)
    asyncio.run(reserve.handle({"payload": {}}))

    assert _origin_of(seen[0]) == "reserve"


def test_unknown_origin_is_refused():
    with pytest.raises(ValueError), origin.acting_as("robot"):
        pass


# --- scorecard --------------------------------------------------------------------
def _agent_draft(idea: str, text: str) -> str:
    with origin.acting_as(origin.AGENT):
        return save_content(idea, "mastodon", text, new_line=True)["id"]


def test_scorecard_counts_unchanged_edited_rejected_and_pending():
    idea = store_idea("t", "body", ["mastodon"], kind=RECURRING)
    approved = _agent_draft(idea, "a")
    approve_content(approved)
    edited = _agent_draft(idea, "b")
    save_content(idea, "mastodon", "b, fixed", replaces=edited)  # operator edit
    rejected = _agent_draft(idea, "c")
    reject_content(rejected)
    _agent_draft(idea, "d")  # pending

    (agent,) = [s for s in scorecard.scorecard("agent")]

    assert (agent["platform"], agent["kind"]) == ("mastodon", RECURRING)
    assert agent["reviewed"] == 3
    assert (agent["approved_unchanged"], agent["edited"], agent["rejected"]) == (
        1,
        1,
        1,
    )
    assert agent["pending"] == 1
    assert agent["unchanged_pct"] == pytest.approx(33.3)
    assert agent["rejected_in_last_10"] == 1
    assert agent["band"] == 0
    assert agent["next"].startswith("Familiar needs 12 more reviewed")


def test_drafts_without_origin_count_nowhere():
    idea = store_idea("t", "body", ["mastodon"])
    old = save_content(idea, "mastodon", "x")["id"]
    get_pool().execute("UPDATE contents SET origin = NULL WHERE id = ?", (old,))
    get_pool().commit()

    assert scorecard.scorecard() == []


@pytest.mark.parametrize(
    ("reviewed", "pct", "days", "recent", "band", "next_start"),
    [
        (5, 100.0, 1, 0, 0, "Familiar needs 10 more reviewed"),
        (20, 70.0, 20, 0, 0, "Familiar needs 80% approved unchanged"),
        (20, 85.0, 3, 0, 1, "Trusted needs 10 more reviewed"),
        (40, 95.0, 20, 1, 1, "Trusted needs no rejection in the last 10"),
        (40, 95.0, 20, 0, 2, "Delegated needs M31"),
    ],
)
def test_bands_follow_the_plan_thresholds(
    reviewed, pct, days, recent, band, next_start
):
    level, needs = scorecard.band(reviewed, pct, days, recent)
    assert level == band
    assert needs.startswith(next_start)


def test_scorecard_is_readable_by_agents_and_checks_origin():
    assert actions.run("scorecard.show", {}, origin="agent")["count"] == 0
    with pytest.raises(ActionError) as bad:
        actions.run("scorecard.show", {"origin": "robot"}, origin="agent")
    assert bad.value.code == "invalid"


# --- quest line -------------------------------------------------------------------
def test_every_platform_has_the_five_steps_with_unlocks():
    lines = actions.run("progress.show", {}, origin="agent")["platforms"]

    assert {line["platform"] for line in lines} >= {"mastodon", "bluesky", "lens"}
    for line in lines:
        assert [step["key"] for step in line["steps"]] == list(ladder.STEPS)
        assert all(step["unlocks"] for step in line["steps"])
        assert line["done"] == sum(step["done"] for step in line["steps"])


def test_a_short_reserve_leaves_the_reserve_step_open(monkeypatch):
    monkeypatch.setenv("VARIANT_RESERVE", "2")
    registry.save({"variant_reserve": 2})
    store_idea("Weekly", "body", ["mastodon"], kind=RECURRING)

    (line,) = ladder.ladder("mastodon")
    step = {s["key"]: s for s in line["steps"]}["reserve"]

    assert step["done"] is False
    assert step["detail"] == "2 drafts short"


@pytest.mark.parametrize(
    ("mode", "publish", "connected", "confirmed", "drafts", "level"),
    [
        ("off", False, False, False, False, None),
        ("off", False, True, False, False, "observe"),
        ("off", False, True, False, True, "draft"),
        ("dry", False, True, False, True, "rehearse"),
        ("live", True, True, True, True, "live"),
        ("live", True, True, False, True, "rehearse"),
    ],
)
def test_trust_levels_describe_the_state(
    monkeypatch, mode, publish, connected, confirmed, drafts, level
):
    registry.save({"scheduler_mode": mode, "publish_enabled": publish})

    assert (
        ladder.trust_level(
            "mastodon", connected=connected, confirmed=confirmed, has_drafts=drafts
        )
        == level
    )


def test_off_and_gone_accounts_are_not_shown_as_ready(monkeypatch):
    registry.save({"publishable_platforms": ["mastodon"], "api_platforms": ["threads"]})
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "pretend")
    (threads,) = ladder.ladder("threads")
    assert (threads["on"], threads["connected"]) == (False, True)
    assert threads["level"] is None  # connected, yet nothing is posted there

    # Checked once, and the account is gone since: neither step is done any more.
    events.record("probe.changed", platform="threads", live=True)
    checked = {s["key"]: s["done"] for s in ladder.ladder("threads")[0]["steps"]}
    assert checked["connected"] and checked["checked"]
    monkeypatch.delenv("THREADS_ACCESS_TOKEN")
    gone = {s["key"]: s["done"] for s in ladder.ladder("threads")[0]["steps"]}
    assert not gone["connected"] and not gone["checked"]


# --- quests -----------------------------------------------------------------------
def test_quests_list_missing_drafts_short_reserves_and_waiting_replies():
    registry.save({"variant_reserve": 1, "publishable_platforms": ["lens"]})
    idea = store_idea("Launch", "body", ["mastodon", "bluesky"])
    save_content(idea, "mastodon", "drafted")
    store_idea("Weekly", "body", ["lens"], kind=RECURRING)
    engagement_store.save_inbox(
        "bluesky",
        [InboxItem("r1", "reply", "@a", "hi", "https://bsky.app/x")],
        {},
    )

    found = {q["kind"]: q for q in quests.quests()}

    missing = [
        q for q in quests.quests("missing_draft") if q["input"] == {"idea_ids": [idea]}
    ]
    assert missing[0]["platforms"] == ["bluesky"]
    assert missing[0]["action"] == "drafts.generate"
    assert found["reserve_short"]["platform"] == "lens"
    assert found["reserve_short"]["action"] is None
    assert found["replies_waiting"]["count"] == 1
    assert [q["kind"] for q in quests.quests(platform="lens")] == [
        "missing_draft",
        "reserve_short",
    ]


def test_quests_are_readable_by_agents_and_check_kind():
    assert "quests" in actions.run("quests.list", {}, origin="agent")
    with pytest.raises(ActionError) as bad:
        actions.run("quests.list", {"kind": "nope"}, origin="agent")
    assert bad.value.code == "invalid"


# --- streak and recap (M29S3) -----------------------------------------------------
NOW = __import__("datetime").datetime(
    2026, 12, 16, 12, 0, tzinfo=__import__("datetime").UTC
)


def _published_at(day: str, *, likes: int = 0) -> int:
    from autonomedia.core.database import (
        claim_content_for_publish,
        finish_publish_attempt,
    )
    from autonomedia.core.status import PUBLISHED

    idea = store_idea(f"t {day}", "body", ["mastodon"])
    content = save_content(idea, "mastodon", f"b {day}")["id"]
    approve_content(content)
    attempt = claim_content_for_publish(content)
    finish_publish_attempt(attempt, content, PUBLISHED, url=f"https://m/{day}")
    get_pool().execute(
        "UPDATE post_history SET last_posted_at = ? WHERE id = ?",
        (f"{day}T10:00:00+00:00", attempt),
    )
    if likes:
        get_pool().execute(
            "INSERT INTO post_metrics (history_id, platform, likes, reposts, replies, "
            "fetched_at) VALUES (?, 'mastodon', ?, 0, 0, ?)",
            (attempt, likes, NOW.isoformat()),
        )
    get_pool().commit()
    return attempt


def _states(result) -> dict[str, str]:
    return {week["start"]: week["state"] for week in result["weeks"]}


def test_streak_counts_kept_weeks_and_a_missed_week_breaks_it():
    from autonomedia.progress import streak

    _published_at("2026-11-24")
    _published_at("2026-12-01")

    result = streak.streak(NOW)

    assert _states(result) == {
        "2026-12-14": "running",
        "2026-12-07": "missed",
        "2026-11-30": "kept",
        "2026-11-23": "kept",
    }
    assert (result["current"], result["best"]) == (0, 2)


def test_a_declared_break_is_grace_and_bad_entries_are_listed():
    from autonomedia.progress import streak

    _published_at("2026-11-24")
    _published_at("2026-12-01")
    registry.save({"declared_breaks": ["2026-12-08..2026-12-10", "soon"]})

    result = streak.streak(NOW)

    assert _states(result)["2026-12-07"] == "grace"
    assert (result["current"], result["grace_weeks"]) == (2, 1)
    assert result["ignored_breaks"] == ["soon"]


def test_a_halt_during_the_week_is_grace():
    from autonomedia.core import events
    from autonomedia.progress import streak

    _published_at("2026-12-01")
    events.record("scheduler.halted", reason="needs review")
    get_pool().execute(
        "UPDATE events SET ts = '2026-12-09T08:00:00.000+00:00' "
        "WHERE kind = 'scheduler.halted'"
    )
    get_pool().commit()

    assert _states(streak.streak(NOW))["2026-12-07"] == "grace"


def test_a_publish_this_week_counts_at_once():
    from autonomedia.progress import streak

    _published_at("2026-12-08")
    _published_at("2026-12-15")

    result = streak.streak(NOW)

    assert _states(result)["2026-12-14"] == "kept"
    assert result["current"] == 2


def test_no_publish_no_streak():
    from autonomedia.progress import streak

    assert streak.streak(NOW) == {
        "current": 0,
        "best": 0,
        "grace_weeks": 0,
        "weeks": [],
        "ignored_breaks": [],
    }


def test_recap_compares_last_week_with_the_ninety_day_average():
    from autonomedia.observe import store as observe_store
    from autonomedia.progress import recap

    for day in ("2026-12-08", "2026-12-09"):  # last week: 2 posts, 10 likes
        _published_at(day, likes=5)
    first = __import__("datetime").date(2026, 9, 10)
    for n in range(13):  # baseline: 13 posts in the 90 days before = 1.0 a week
        day = first + __import__("datetime").timedelta(days=6 * n)  # up to 11-21
        _published_at(day.isoformat(), likes=1)
    observe_store.sync_cards(
        [
            {
                "key": "k",
                "rule": "window",
                "title": "Use 09:00-11:00?",
                "action": "settings.set",
                "input": {"key": "posting_windows", "value": "09:00-11:00"},
                "score": 1,
            }
        ]
    )

    result = recap.recap(NOW)

    assert (result["week_start"], result["week_end"]) == ("2026-12-07", "2026-12-13")
    posts = result["numbers"]["posts"]
    assert posts["week"] == 2
    assert posts["baseline"] == 1.0
    assert posts["delta_pct"] == 98  # 2 against 13 / (90 / 7) = 1.01
    assert result["numbers"]["engagement"]["week"] == 10
    assert result["suggestion"]["title"] == "Use 09:00-11:00?"


def test_streak_and_recap_are_read_actions():
    assert actions.run("streak.show", {}, origin="agent")["current"] == 0
    assert "numbers" in actions.run("recap.show", {}, origin="agent")


def test_the_streak_reads_only_weeks_whose_events_are_kept():
    """Audit v3.0 D6: weeks older than events_days could not show a halt."""
    from autonomedia.progress import streak

    _published_at("2026-10-06")
    _published_at("2026-11-17")
    assert min(_states(streak.streak(NOW))) == "2026-10-05"
    registry.save({"events_days": 30, "confidence_delegated_days": 14})

    weeks = _states(streak.streak(NOW))

    assert min(weeks) == "2026-11-16"
    assert weeks["2026-11-16"] == "kept"
