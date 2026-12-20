"""M29S2: draft origin, the setup quest line, quests and the read-only scorecard."""

from __future__ import annotations

import asyncio

import pytest

from autonomedia import actions, reserve
from autonomedia.actions import ActionError
from autonomedia.apis import InboxItem
from autonomedia.core import origin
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


# --- quests -----------------------------------------------------------------------
def test_quests_list_missing_drafts_short_reserves_and_waiting_replies():
    registry.save({"variant_reserve": 1})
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
