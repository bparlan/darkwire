"""M38S1: ideas on one topic become a campaign, and their texts take turns.

* Joining and leaving change only the membership, and are undone exactly.
* Offers are made for a shared topic, never applied; *not now* hides one.
* Turn: the others wait their share after a text posted on a platform.
* Spread: a topic waits before it posts on another platform.
* Neither holds a one-shot, a pair close to its longest gap, or the operator.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions, campaigns
from autonomedia.actions import ActionError
from autonomedia.core.config import registry
from autonomedia.core.database import (
    UnknownIdea,
    approve_content,
    archive_idea,
    close_connection,
    get_content,
    get_idea,
    get_pool,
    init_db,
    join_campaign,
    leave_campaign,
    pause_content,
    pause_idea,
    restore_campaigns,
    save_content,
    set_idea_kind,
    store_idea,
)
from autonomedia.publish.preflight import _ignore_manual_blocks
from autonomedia.rail import rail_payload
from autonomedia.scheduler import CAMPAIGN_REASONS, schedule_view
from autonomedia.web.main import app

TURN, SPREAD = CAMPAIGN_REASONS["turn"], CAMPAIGN_REASONS["spread"]
NOW = datetime.now(UTC)
EVERY = 28


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "campaigns.db"))
    monkeypatch.setenv("POSTING_WINDOWS", "any")
    init_db()
    registry.save({"publishable_platforms": ["mastodon", "x"]})
    try:
        yield
    finally:
        close_connection()


def idea(topic: str = "Linktree", platforms=("mastodon", "x"), kind="recurring") -> str:
    idea_id = store_idea(topic, f"Words of {topic}.", list(platforms), kind=kind)
    get_pool().execute(
        "UPDATE ideas SET cooldown_hours = ?, max_gap_days = 45 WHERE id = ?",
        (EVERY * 24, idea_id),
    )
    get_pool().commit()
    return idea_id


_count = 0


def text(idea_id: str, platform: str, *, approve: bool = True) -> str:
    global _count
    _count += 1
    row = save_content(idea_id, platform, f"Text {_count}.", new_line=True)["id"]
    if approve:
        approve_content(row)
    return str(row)


def posted(idea_id: str, platform: str, days_ago: float) -> None:
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "last_posted_at) VALUES (?, ?, 'published', ?, ?)",
        (
            idea_id,
            platform,
            text(idea_id, platform),
            (NOW - timedelta(days=days_ago)).isoformat(),
        ),
    )
    get_pool().commit()


def row(content_id: str, days: float = 0) -> dict:
    view = schedule_view(NOW + timedelta(days=days), check_session=False)
    return next(item for item in view["rows"] if item["content_id"] == content_id)


def blocks(content_id: str, days: float = 0) -> list[str]:
    return row(content_id, days)["blocks"]


# --- membership ------------------------------------------------------------------
def test_join_and_leave_are_undone_exactly_and_touch_nothing_else():
    one, two, three = idea(), idea(), idea("Other")
    draft = text(one, "x")
    before = get_idea(one)

    first = join_campaign([one, two])
    assert first["before"] == {one: None, two: None}
    again = join_campaign([three, two])  # joins the campaign that exists
    assert again["id"] == first["id"] and again["before"][two] == first["id"]
    assert get_idea(three)["campaign_id"] == first["id"]

    restore_campaigns(again["before"])
    assert get_idea(three)["campaign_id"] is None
    left = leave_campaign([one, two])
    assert get_idea(one) == before
    restore_campaigns(left["before"])
    assert get_idea(two)["campaign_id"] == first["id"]
    assert get_content(draft)["approved_at"]

    for wrong in ([one], [one, one]):
        with pytest.raises(ValueError, match="at least two"):
            join_campaign(wrong)
    with pytest.raises(UnknownIdea):
        join_campaign([one, "nope"])
    with pytest.raises(ValueError, match="unknown campaign"):
        restore_campaigns({one: "nope"})


def test_a_shared_topic_is_offered_until_joined_or_put_off():
    one, two = idea("Grass Ref"), idea("grass  REF ")
    gone = idea("Alone")
    archive_idea(idea("Alone"))
    assert [offer["topic"] for offer in campaigns.offers()] == ["Grass Ref"]
    card = next(c for c in rail_payload()["needs"] if c["key"] == "campaigns")
    assert card["title"] == "1 topic has several texts" and card["view"] == "ideas"

    campaigns.hide_offer("GRASS ref")
    assert campaigns.offers() == []
    campaigns.hide_offer("Grass Ref", hidden=False)

    join_campaign([one, two])
    assert campaigns.offers() == []
    (found,) = campaigns.overview()["campaigns"]
    assert found["name"] == "Grass Ref"
    assert [member["id"] for member in found["ideas"]] == [one, two]

    third = idea("Grass Ref")
    assert len(campaigns.offers()[0]["ideas"]) == 3  # a new text may join
    campaigns.leave([third, one])
    assert campaigns.offers() == []  # leaving is an answer too
    assert get_idea(gone)["campaign_id"] is None


# --- turns -----------------------------------------------------------------------
def test_two_texts_alternate_every_half_interval():
    one, two = idea(), idea()
    posted(one, "mastodon", 2)
    other = text(two, "mastodon")
    assert TURN not in blocks(other)  # not a campaign yet

    join_campaign([one, two])
    held = row(other)
    assert TURN in held["blocks"] and held["state"] == "waiting"
    until = datetime.fromisoformat(held["next_due"]) - NOW
    assert timedelta(days=EVERY / 2 - 2.1) < until < timedelta(days=EVERY / 2 - 1.9)
    assert TURN not in blocks(other, days=EVERY / 2 - 1.9)

    pause_idea(one)  # one active text: nobody to share the interval with
    assert datetime.fromisoformat(row(other)["next_due"]) - NOW > timedelta(days=25)


def test_the_last_poster_waits_while_the_other_only_needs_time():
    one, two = idea(), idea()
    join_campaign([one, two])
    posted(two, "mastodon", 60)
    posted(one, "mastodon", 30)
    again = text(one, "mastodon")
    assert TURN not in blocks(again)  # the other has no text: do not wait for it

    waits_for_review = text(two, "mastodon", approve=False)
    assert TURN not in blocks(again)
    approve_content(waits_for_review)
    assert TURN in blocks(again) and TURN not in blocks(waits_for_review)
    pause_content(waits_for_review)
    assert TURN not in blocks(again)


def test_a_topic_spreads_over_the_platforms():
    one, two = idea(), idea()
    join_campaign([one, two])
    posted(one, "x", 0.1)
    same, other = text(one, "mastodon"), text(two, "mastodon")
    for held in (same, other):
        # M47: 28 days for two texts on two platforms are steps of 7 days.
        assert SPREAD in blocks(held, days=5) and SPREAD not in blocks(held, days=6)

    alone = idea("Alone")
    posted(alone, "x", 0.1)
    assert SPREAD in blocks(text(alone, "mastodon"))
    news = idea("News", kind="one_shot")
    posted(news, "x", 0.1)
    # M47S2: a one-time idea reaches two platforms 3 days apart, or all at once.
    later = text(news, "mastodon")
    assert SPREAD in blocks(later, days=2) and SPREAD not in blocks(later, days=3)
    set_idea_kind(news, "one_shot", right_away=True)
    assert SPREAD not in blocks(later)


def test_a_promise_and_the_operator_come_first():
    one, two = idea(), idea()
    join_campaign([one, two])
    posted(one, "mastodon", 43)  # its longest gap is 45 days
    posted(two, "mastodon", 1)
    posted(two, "x", 0.1)
    urgent = blocks(text(one, "mastodon"))
    assert TURN not in urgent and SPREAD not in urgent
    assert _ignore_manual_blocks(TURN) and _ignore_manual_blocks(SPREAD)


# --- the interfaces --------------------------------------------------------------
def test_the_routes_and_actions():
    one, two = idea(), idea()
    client = TestClient(app)
    assert client.get("/api/campaigns").json()["offers"][0]["topic"] == "Linktree"
    joined = client.post("/api/campaigns/join", json={"idea_ids": [one, two]}).json()
    listed = client.get("/api/ideas").json()
    assert {row["campaign_id"] for row in listed} == {joined["id"]}
    back = client.post("/api/campaigns/restore", json={"before": joined["before"]})
    assert back.json() == {"restored": True}
    hidden = client.post("/api/campaigns/offers", json={"topic": "Linktree"})
    assert hidden.json() == {"hidden": True} and not campaigns.offers()

    bad = client.post("/api/campaigns/join", json={"idea_ids": [one, one]})
    assert bad.status_code == 422
    unknown = client.post("/api/campaigns/leave", json={"idea_ids": ["nope"]})
    assert unknown.status_code == 404

    assert actions.run("campaigns.list", {}, origin="agent")["campaigns"] == []
    with pytest.raises(ActionError):
        actions.run("campaigns.join", {"idea_ids": [one, two]}, origin="agent")
    done = actions.run("campaigns.join", {"idea_ids": [one, two]}, origin="operator")
    assert get_idea(one)["campaign_id"] == done["id"]
    actions.run("campaigns.leave", {"idea_ids": [one]}, origin="operator")
    with pytest.raises(ActionError):
        actions.run("campaigns.leave", {"idea_ids": ["nope"]}, origin="operator")
