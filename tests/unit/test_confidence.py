"""M31S1: bands from settings, "likely fine" first, approve a Trusted scope, events."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from autonomedia import actions, review
from autonomedia.actions import ActionError
from autonomedia.core import origin
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    get_content,
    get_pool,
    init_db,
    reject_content,
    save_content,
    store_idea,
)
from autonomedia.progress import confidence, scorecard

LOW = {
    "confidence_familiar_reviewed": 2,
    "confidence_familiar_unchanged_pct": 80,
    "confidence_trusted_reviewed": 4,
    "confidence_trusted_days": 3,
    "confidence_trusted_unchanged_pct": 90,
    "confidence_trusted_recent": 10,
}


@pytest.fixture(autouse=True)
def _db():
    init_db()
    registry.save(LOW)


def _reviewed(n: int, *, days_apart: float = 1.0, who: str = origin.AGENT) -> None:
    """``n`` approved drafts of one-shot Mastodon ideas, decisions days apart."""
    start = datetime.now(UTC) - timedelta(days=n * days_apart)
    for i in range(n):
        idea = store_idea(f"old {who} {i}", "Body.", ["mastodon"])
        with origin.acting_as(who):
            content = save_content(idea, "mastodon", f"Fine draft {i}.")["id"]
        approve_content(content)
        at = (start + timedelta(days=i * days_apart)).strftime("%Y-%m-%d %H:%M:%S")
        get_pool().execute(
            "UPDATE contents SET approved_at = ? WHERE id = ?", (at, content)
        )
    get_pool().commit()


def _queued(text: str = "A new draft.", who: str = origin.AGENT) -> str:
    idea = store_idea(f"new {text}", "Body.", ["mastodon"])
    with origin.acting_as(who):
        return str(save_content(idea, "mastodon", text)["id"])


def _events(kind: str) -> list[dict]:
    rows = (
        get_pool().execute("SELECT data FROM events WHERE kind = ?", (kind,)).fetchall()
    )
    return [json.loads(row["data"]) for row in rows]


def test_band_thresholds_come_from_the_settings():
    assert scorecard.band(3, 100.0, 1, 0)[0] == 1  # familiar at 2 reviews
    registry.save({"confidence_familiar_reviewed": 5})
    assert scorecard.band(3, 100.0, 1, 0)[0] == 0
    registry.save({"confidence_familiar_reviewed": 15})
    assert scorecard.band(3, 100.0, 1, 0)[1].startswith(
        "Familiar needs 12 more reviewed"
    )


def test_likely_fine_drafts_come_first_and_are_marked():
    _reviewed(2)
    operator_draft = _queued("Written by hand.", who=origin.OPERATOR)
    agent_draft = _queued("Written by the agent.")

    items = review.queue()

    assert [item["id"] for item in items][0] == agent_draft
    first = items[0]
    assert first["scope"] == "agent|mastodon|one_shot"
    assert (first["band"], first["likely_fine"], first["ok"]) == (1, True, True)
    other = next(item for item in items if item["id"] == operator_draft)
    assert (other["band"], other["likely_fine"]) == (0, False)


def test_drafts_without_origin_stay_at_band_zero():
    _reviewed(2)
    content = _queued()
    get_pool().execute("UPDATE contents SET origin = NULL WHERE id = ?", (content,))
    get_pool().commit()

    (item,) = [i for i in review.queue() if i["id"] == content]

    assert (item["band"], item["likely_fine"]) == (0, False)


def test_approve_scope_needs_trusted():
    _reviewed(2)  # familiar only
    _queued()

    with pytest.raises(ActionError) as below:
        confidence.approve_scope("agent", "mastodon", "one_shot")
    assert below.value.code == "conflict"


def test_approve_scope_approves_exactly_that_scopes_passing_drafts():
    _reviewed(4)
    mine = [_queued("One more."), _queued("And another.")]
    hand = _queued("Not this one.", who=origin.OPERATOR)

    listed = confidence.trusted_scopes()
    result = actions.run(
        "review.approve_scope",
        {"origin": "agent", "platform": "mastodon", "kind": "one_shot"},
        origin="operator",
    )

    assert listed == [
        {
            "scope": "agent|mastodon|one_shot",
            "origin": "agent",
            "platform": "mastodon",
            "kind": "one_shot",
            "passing": 2,
        }
    ]
    assert sorted(result["approved"]) == sorted(mine)
    assert all(get_content(c)["approved_at"] for c in mine)
    assert get_content(hand)["approved_at"] is None


@pytest.mark.parametrize("who", ["agent", "chat"])
def test_agents_and_chat_cannot_approve_a_scope(who):
    with pytest.raises(ActionError) as refused:
        actions.run(
            "review.approve_scope",
            {"origin": "agent", "platform": "mastodon", "kind": "one_shot"},
            origin=who,
        )
    assert refused.value.code == "refused"


def test_sync_records_each_band_change_once():
    _reviewed(2)

    assert confidence.sync() == {"promoted": ["agent|mastodon|one_shot"], "demoted": []}
    assert confidence.sync() == {"promoted": [], "demoted": []}
    (promoted,) = _events("confidence.promoted")
    assert (promoted["scope"], promoted["was"], promoted["now"]) == (
        "agent|mastodon|one_shot",
        0,
        1,
    )

    # Two rejections pull the approved share under 80 %.
    for text in ("Bad one.", "Bad two."):
        reject_content(_queued(text))
    assert confidence.sync()["demoted"] == ["agent|mastodon|one_shot"]
    assert _events("confidence.demoted")[0]["now"] == 0


def test_a_new_scope_at_band_zero_records_nothing():
    _queued()
    reject_content(_queued("Rejected."))

    assert confidence.sync() == {"promoted": [], "demoted": []}
    assert _events("confidence.promoted") == []


def test_plan_queues_a_sync_only_when_due():
    from autonomedia.core import jobs

    assert confidence.plan() == {"queued": 1}
    (job,) = jobs.active(confidence.JOB_KIND)
    jobs.finish(job["id"])
    confidence.sync()
    assert confidence.plan() == {"queued": 0}


def test_approve_scope_skips_per_item_and_never_lists_a_missing_row(monkeypatch):
    """Audit v3.0 A6: a ``None`` return or an error is skipped, not approved."""
    _reviewed(4)
    gone, kept = _queued("Gone meanwhile."), _queued("Still here.")
    real = review.approve_content
    monkeypatch.setattr(
        review,
        "approve_content",
        lambda content_id: None if content_id == gone else real(content_id),
    )

    result = confidence.approve_scope("agent", "mastodon", "one_shot")

    assert result["approved"] == [kept]
    assert [(row["id"], row["reason"]) for row in result["skipped"]] == [
        (gone, "the draft no longer exists")
    ]


def test_a_reset_between_reads_survives_a_sync():
    """Audit v3.0 A2: sync reads and writes the band store in one transaction."""
    _reviewed(4)
    confidence.sync()
    key = "agent|mastodon|one_shot"
    confidence.reset_since(key)
    after_reset = confidence.stored()[key]["since"]

    confidence.sync()

    assert confidence.stored()[key]["since"] == after_reset
