"""M31S2: the Delegated band. Offered, switched on by the operator, vetoable,
demoted automatically. Every test starts from a Trusted agent scope."""

from __future__ import annotations

import json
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
    init_db,
    reject_content,
    save_content,
    set_runtime_flag,
    store_idea,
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
