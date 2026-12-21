"""M31S2: the Delegated band. Offered, switched on by the operator, vetoable,
demoted automatically. Every test starts from a Trusted agent scope."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from autonomedia import actions, scheduler
from autonomedia.actions import ActionError
from autonomedia.core import events, first_post, origin
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    edit_idea,
    finish_publish_attempt,
    get_content,
    get_pool,
    idea_origin,
    init_db,
    reject_content,
    save_content,
    set_runtime_flag,
    store_idea,
    update_runtime_json,
)
from autonomedia.core.status import NEEDS_REVIEW
from autonomedia.progress import confidence, delegation
from autonomedia.publish import preflight

SCOPE = "agent|mastodon|one_shot"
LOW = {
    "confidence_familiar_reviewed": 2,
    "confidence_familiar_unchanged_pct": 80,
    "confidence_trusted_reviewed": 4,
    "confidence_trusted_days": 3,
    "confidence_trusted_unchanged_pct": 90,
    "confidence_trusted_recent": 10,
}


@pytest.fixture(autouse=True)
def _trusted(monkeypatch):
    init_db()
    registry.save(LOW)
    monkeypatch.setattr(first_post, "confirmed", lambda platform: {"confirmed_at": "x"})
    start = datetime.now(UTC) - timedelta(days=5)
    for i in range(4):
        idea = store_idea(f"old {i}", "Body.", ["mastodon"])
        with origin.acting_as(origin.AGENT):
            content = save_content(idea, "mastodon", f"Fine draft {i}.")["id"]
        approve_content(content)
        at = (start + timedelta(days=i)).strftime("%Y-%m-%d %H:%M:%S")
        get_pool().execute(
            "UPDATE contents SET approved_at = ? WHERE id = ?", (at, content)
        )
    get_pool().commit()
    confidence.sync()
    assert confidence.bands()[SCOPE] == confidence.TRUSTED


def _held_since(days: float) -> None:
    store = confidence.stored()
    store[SCOPE]["since"] = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    set_runtime_flag(confidence.BANDS_FLAG, json.dumps(store))


def _queued(text: str = "A new draft.") -> str:
    idea = store_idea(f"new {text}", "Body.", ["mastodon"])
    with origin.acting_as(origin.AGENT):
        return str(save_content(idea, "mastodon", text)["id"])


def _delegated() -> None:
    _held_since(20)
    delegation.delegate(SCOPE, True)


def _facts() -> dict[str, dict]:
    return {f["name"]: f for f in delegation.offer(SCOPE)["facts"]}


def _events(kind: str) -> list[dict]:
    rows = (
        get_pool().execute("SELECT data FROM events WHERE kind = ?", (kind,)).fetchall()
    )
    return [json.loads(row["data"]) for row in rows]


# --- offer ----------------------------------------------------------------------
def test_offered_after_enough_clean_days_at_trusted():
    assert delegation.offer(SCOPE)["eligible"] is False
    assert _facts()["days"]["ok"] is False

    _held_since(20)

    offered = delegation.offer(SCOPE)
    assert offered["eligible"] is True
    assert _facts()["engagement"]["detail"].startswith("not judged")


def test_a_needs_review_or_a_halt_blocks_the_offer():
    _held_since(20)
    content = _queued("Tried once.")
    approve_content(content)
    attempt = claim_content_for_publish(content)
    finish_publish_attempt(attempt, content, NEEDS_REVIEW, error="unclear")

    assert _facts()["clean"]["ok"] is False

    get_pool().execute("DELETE FROM post_history")
    get_pool().commit()
    events.record("scheduler.halted", platform="mastodon", reason="test")
    assert _facts()["clean"]["ok"] is False


def test_engagement_below_baseline_blocks_once_judged(monkeypatch):
    _held_since(20)
    from autonomedia.engagement import store

    now = datetime.now(UTC)
    rows = [
        {
            "origin": "agent",
            "idea_kind": "one_shot",
            "posted_at": now.isoformat(),
            "likes": 1,
        }
        for _ in range(3)
    ] + [
        {
            "origin": "operator",
            "idea_kind": "one_shot",
            "posted_at": (now - timedelta(days=30)).isoformat(),
            "likes": 20,
        }
        for _ in range(6)
    ]
    monkeypatch.setattr(store, "posts_with_metrics", lambda days, platform=None: rows)

    judged, _ = delegation.engagement(SCOPE)

    assert judged is False
    assert delegation.offer(SCOPE)["eligible"] is False


# --- switch ---------------------------------------------------------------------
def test_turning_on_needs_an_offer_and_off_always_works():
    with pytest.raises(ActionError) as refused:
        actions.run(
            "confidence.delegate", {"scope": SCOPE, "on": True}, origin="operator"
        )
    assert refused.value.code == "conflict"
    assert "days" in refused.value.hint

    _held_since(20)
    on = actions.run(
        "confidence.delegate", {"scope": SCOPE, "on": True}, origin="operator"
    )
    off = actions.run(
        "confidence.delegate", {"scope": SCOPE, "on": False}, origin="operator"
    )

    assert (on["delegated"], off["delegated"]) == (True, False)
    assert len(_events("confidence.delegated")) == 1
    assert len(_events("confidence.undelegated")) == 1


@pytest.mark.parametrize("who", ["agent", "chat"])
def test_only_the_operator_switches(who):
    _held_since(20)
    with pytest.raises(ActionError) as refused:
        actions.run("confidence.delegate", {"scope": SCOPE, "on": True}, origin=who)
    assert refused.value.code == "refused"


# --- auto-approval --------------------------------------------------------------
def test_nothing_is_approved_without_delegation():
    content = _queued()

    assert delegation.run() == {"demoted": {}, "approved": {}}
    assert get_content(content)["approved_at"] is None


def test_auto_approval_respects_the_cap_and_opens_a_veto_window():
    registry.save({"confidence_daily_cap": 2, "confidence_veto_hours": 6})
    queued = [_queued(f"Draft {n}.") for n in range(3)]
    _delegated()

    result = delegation.run()

    approved = result["approved"][SCOPE]
    assert len(approved) == 2 and set(approved) < set(queued)  # two a day
    row = get_content(approved[0])
    assert row["approved_at"] and row["auto_approved_at"]
    veto = datetime.fromisoformat(row["veto_until"])
    assert timedelta(hours=5.9) < veto - datetime.now(UTC) <= timedelta(hours=6)
    (left,) = set(queued) - set(approved)
    assert get_content(left)["approved_at"] is None
    assert len(_events("confidence.auto_approved")) == 2
    assert delegation.run()["approved"] == {}  # the cap holds for 24 hours


def test_exclusions_wait_for_the_operator(monkeypatch):
    link = _queued("Read https://new.example/post now.")
    handle = _queued("Thanks @stranger for this.")
    edited = _queued("Edited idea draft.")
    idea_id = get_content(edited)["idea_id"]
    edit_idea(idea_id, topic="Changed by hand")
    _delegated()

    reasons = {
        c: delegation.excluded({**get_content(c), "idea_id": get_content(c)["idea_id"]})
        for c in (link, handle, edited)
    }
    delegation.run()

    assert reasons[link].startswith("link new to the ledger")
    assert reasons[handle].startswith("handle not in the Brand Ledger")
    assert reasons[edited] == "the operator edited this idea"
    assert all(get_content(c)["approved_at"] is None for c in (link, handle, edited))

    monkeypatch.setattr(first_post, "confirmed", lambda platform: None)
    plain = _queued("Plain and fine.")
    assert delegation.excluded(get_content(plain)) == (
        "the platform's first post is not confirmed"
    )


# --- veto window ----------------------------------------------------------------
def test_the_scheduler_and_the_preflight_wait_out_the_veto_window(monkeypatch):
    content = _queued()
    _delegated()
    delegation.run()
    monkeypatch.setenv("PUBLISH_ENABLED", "true")

    row = next(
        r
        for r in scheduler.schedule_view(check_session=False)["rows"]
        if r["content_id"] == content
    )
    assert any(b.startswith("auto-approved: veto window until") for b in row["blocks"])
    with pytest.raises(preflight.PublishConflict, match="veto window"):
        preflight.check_publish_ready(content)

    approve_content(content)  # "approve now" clears it
    assert get_content(content)["veto_until"] is None
    assert delegation.waiting() == []


def test_waiting_lists_drafts_in_their_window():
    content = _queued()
    _delegated()
    delegation.run()

    assert [row["id"] for row in delegation.waiting()] == [content]


# --- demotion -------------------------------------------------------------------
def test_a_vetoed_draft_demotes_the_scope():
    content = _queued()
    _delegated()
    delegation.run()

    reject_content(content)
    result = delegation.run()

    assert SCOPE in result["demoted"]
    assert SCOPE not in delegation.delegated()
    (demoted,) = [e for e in _events("confidence.demoted") if e.get("was") == 3]
    assert demoted["now"] == 2 and "rejected" in demoted["reason"]
    assert delegation.offer(SCOPE)["eligible"] is False  # Trusted time restarted


def test_a_needs_review_demotes_the_scope():
    _delegated()
    content = _queued("Posted unclearly.")
    approve_content(content)
    attempt = claim_content_for_publish(content)
    finish_publish_attempt(attempt, content, NEEDS_REVIEW, error="unclear")

    assert delegation.run()["demoted"][SCOPE].startswith("needs_review")


def test_losing_trusted_demotes_the_scope():
    _delegated()
    registry.save({"confidence_trusted_reviewed": 50})

    assert delegation.run()["demoted"][SCOPE] == "the scope is no longer Trusted"


def test_show_lists_the_scope_with_its_offer():
    _held_since(20)

    (scope,) = actions.run("confidence.show", {}, origin="agent")["scopes"]

    assert scope["scope"] == SCOPE
    assert scope["offer"]["eligible"] is True
    assert scope["delegated"] is False


# --- audit v3.0 -------------------------------------------------------------------
def _published(text: str) -> None:
    from autonomedia.core.status import PUBLISHED

    idea = store_idea(f"posted {text}", "Body.", ["mastodon"])
    content = save_content(idea, "mastodon", text)["id"]
    approve_content(content)
    attempt = claim_content_for_publish(content)
    finish_publish_attempt(attempt, content, PUBLISHED, url="https://m/1")


def test_an_agent_idea_drafted_by_the_operator_keeps_the_agents_scope():
    """A1: the operator's screens draft an agent's idea; it stays in agent scope."""
    with origin.acting_as(origin.AGENT):
        idea = store_idea("Agent idea", "Body.", ["mastodon"])
    draft = save_content(idea, "mastodon", "Agent words, drafted by a click.")
    _delegated()

    assert idea_origin(idea) == origin.AGENT
    assert (
        get_pool()
        .execute("SELECT origin FROM contents WHERE id = ?", (draft["id"],))
        .fetchone()[0]
        == origin.AGENT
    )
    # A row stored under the operator's origin for an agent idea (written before
    # v18, or by any other path) that the operator did not type is refused.
    stored = dict(get_content(draft["id"]), origin=origin.AGENT)  # as review lists it
    forged = dict(stored, origin=origin.OPERATOR)
    assert delegation.excluded(forged) == (
        "the idea was written by agent, not operator"
    )
    # Its own scope is the agent's: only a delegated agent scope approves it.
    assert delegation.excluded(stored) is None
    assert delegation.run()["approved"] == {SCOPE: [draft["id"]]}


def test_operator_typed_text_and_older_ideas_stay_the_operators():
    with origin.acting_as(origin.AGENT):
        idea = store_idea("Agent idea", "Body.", ["mastodon"])
    save_content(idea, "mastodon", "Agent words.")
    typed = save_content(
        idea, "mastodon", "My own words.", provider="operator", model="operator"
    )
    row = (
        get_pool()
        .execute("SELECT origin FROM contents WHERE id = ?", (typed["id"],))
        .fetchone()
    )
    assert row[0] == origin.OPERATOR

    get_pool().execute("UPDATE ideas SET origin = NULL WHERE id = ?", (idea,))
    get_pool().commit()
    assert idea_origin(idea) == origin.OPERATOR  # rows before v18


def test_a_scope_switched_off_mid_run_approves_nothing_more(monkeypatch):
    """A2: auto_approve re-checks the switch before each draft."""
    first, second = _queued("First."), _queued("Second.")
    _delegated()
    real = delegation.excluded
    calls: list[str] = []

    def switch_off_after_first(item):
        calls.append(item["id"])
        if len(calls) == 2:
            delegation.delegate(SCOPE, False)
        return real(item)

    monkeypatch.setattr(delegation, "excluded", switch_off_after_first)
    result = delegation.run()

    assert result["approved"][SCOPE] == [calls[0]]
    (left,) = {first, second} - {calls[0]}
    assert get_content(left)["approved_at"] is None


def test_concurrent_switch_writes_do_not_lose_each_other():
    """A2: each read-modify-write of the Delegated store is one transaction."""
    keys = [f"agent|mastodon|k{n}" for n in range(16)]

    def add(key):
        def change(stored):
            stored[key] = {"on_at": "x"}
            return stored

        update_runtime_json(delegation.DELEGATED_FLAG, change)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(add, keys))

    assert set(delegation.delegated()) == set(keys)


def test_demotion_restarts_trusted_time_in_one_write():
    _delegated()
    before = confidence.stored()[SCOPE]["since"]

    delegation.demote(SCOPE, "test")

    assert SCOPE not in delegation.delegated()
    assert confidence.stored()[SCOPE]["since"] > before


def test_auto_approved_drafts_do_not_feed_the_scorecard():
    """A3: only operator decisions count; a veto still counts against it."""
    from autonomedia.progress import scorecard

    def card():
        return next(
            c
            for c in scorecard.scorecard()
            if (c["origin"], c["platform"], c["kind"])
            == ("agent", "mastodon", "one_shot")
        )

    before = card()["reviewed"]
    content = _queued("Auto.")
    _delegated()
    delegation.run()
    assert get_content(content)["auto_approved_at"]
    assert card()["reviewed"] == before

    reject_content(content)
    assert card()["reviewed"] == before + 1
    assert card()["rejected"] == 1


@pytest.mark.parametrize(
    "body",
    [
        "See https://example.co now.",
        "See https://example.com/ now.",
        "go to evil.example/login",
        "Follow nostr:npub1abcdefghij for more.",
    ],
)
def test_links_must_match_a_published_link_exactly(body):
    """A4: exact normalized links, bare domains included; nostr: always waits."""
    _published("Out now: https://example.com/blog/post-1")
    draft = _queued(body)

    reason = delegation.excluded(get_content(draft))

    assert reason is not None
    assert reason.startswith(("link new to the ledger", "nostr:"))


def test_a_published_link_in_another_spelling_passes():
    _published("Out now: https://example.com/blog/post-1")
    draft = _queued("Again: www.Example.com/blog/post-1/ and more.")

    assert delegation.excluded(get_content(draft)) is None


def test_clean_fails_when_events_are_kept_for_fewer_days_than_checked(monkeypatch):
    """D6: retention could have archived a halt inside the window."""
    monkeypatch.setenv("AUTONOMEDIA_EVENTS_DAYS", "30")
    monkeypatch.setenv("CONFIDENCE_DELEGATED_DAYS", "60")
    _held_since(90)

    clean = _facts()["clean"]

    assert clean["ok"] is False
    assert "events are kept 30 days" in clean["detail"]
