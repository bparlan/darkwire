"""M36S1: review one idea at a time, decide a step, and undo it.

* A step asks one text per platform: the newest draft, with older ones along.
  No platform that is off or already has an approved text waiting.
* Failed checks first, then the ideas due soonest.
* One step approves and rejects; a failing draft only on purpose.
* Undo puts drafts back unless a posting attempt exists.
* An edit or a new version can be taken back.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions, review_steps
from autonomedia.actions import ActionError
from autonomedia.ai.freellmapi import RewriteError
from autonomedia.core import events
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    close_connection,
    finish_publish_attempt,
    get_content,
    get_pool,
    init_db,
    pause_idea,
    reject_content,
    save_content,
    store_idea,
)
from autonomedia.core.status import PUBLISHED
from autonomedia.rail import rail_payload
from autonomedia.web.main import app

LINK = "https://start.example.com/page"


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "steps.db"))
    init_db()
    registry.save({"publishable_platforms": ["mastodon", "bluesky"]})
    try:
        yield
    finally:
        close_connection()


def idea(topic: str = "Ref", platforms=("mastodon", "bluesky")) -> str:
    idea_id = store_idea(topic, "Base content.", list(platforms), kind="recurring")
    get_pool().execute("UPDATE ideas SET link_url = ? WHERE id = ?", (LINK, idea_id))
    get_pool().commit()
    return idea_id


def draft(idea_id: str, platform: str = "mastodon", text: str = "A post.", **kw) -> str:
    return save_content(idea_id, platform, f"{text} {LINK}", **kw)["id"]


def publish(content_id: str) -> None:
    approve_content(content_id)
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, PUBLISHED, url="https://m/@o/1")


# --- the steps -------------------------------------------------------------------
def test_a_step_has_the_newest_draft_per_platform_and_its_spares():
    idea_id = idea()
    old = draft(idea_id, text="The first wording of it.")
    new = draft(idea_id, text="Something else entirely now.", new_line=True)
    other = draft(idea_id, "bluesky")

    (step,) = review_steps.steps()

    assert step["idea_id"] == idea_id and step["due_at"] is None
    assert {d["id"] for d in step["drafts"]} == {new, other}
    mastodon = next(d for d in step["drafts"] if d["platform"] == "mastodon")
    assert [spare["id"] for spare in mastodon["older"]] == [old]
    assert mastodon["ok"] and mastodon["chars"] <= mastodon["limit"]


def test_a_platform_with_an_approved_text_waiting_is_not_asked_again():
    idea_id = idea(platforms=("mastodon",))
    ready = draft(idea_id, text="Approved and waiting.")
    approve_content(ready)
    spare = draft(idea_id, text="A different spare text.", new_line=True)
    assert review_steps.steps() == []

    publish(ready)  # spent: now the spare is needed

    (step,) = review_steps.steps()
    assert [d["id"] for d in step["drafts"]] == [spare]
    assert step["due_at"] is not None  # the idea rests first


def test_a_step_says_where_every_platform_stands():
    on = ["mastodon", "bluesky", "x", "threads", "linkedin", "nostr"]
    registry.save({"publishable_platforms": on})
    everywhere = ("mastodon", "bluesky", "x", "threads", "linkedin", "farcaster")
    idea_id = idea(platforms=everywhere)
    draft(idea_id, "mastodon")
    approve_content(draft(idea_id, "bluesky"))
    publish(draft(idea_id, "x"))
    review_steps.reject_content(draft(idea_id, "threads"))

    (step,) = review_steps.steps(idea_id)

    assert {row["platform"]: row["state"] for row in step["platforms"]} == {
        "mastodon": "review",
        "bluesky": "approved",
        "x": "posted",
        "threads": "dropped",
        "linkedin": "none",
        "farcaster": "off",
        "nostr": "unused",
    }
    posted = {row["platform"] for row in step["platforms"] if row["at"]}
    assert posted == {"x"}


def test_a_platform_that_is_off_and_a_paused_idea_are_not_asked():
    off = idea("Off", platforms=("mastodon",))
    draft(off)
    resting = idea("Paused", platforms=("bluesky",))
    draft(resting, "bluesky")
    pause_idea(resting)
    assert [step["topic"] for step in review_steps.steps()] == ["Off"]

    registry.save({"publishable_platforms": ["bluesky"]})

    assert review_steps.steps() == []
    listed = TestClient(app).get("/api/review/ideas").json()
    assert listed["platforms_off"] == ["mastodon"]  # the page says so


def test_failed_checks_come_first_then_the_soonest_due():
    later = idea("Later", platforms=("mastodon",))
    publish(draft(later, text="It went out already."))
    draft(later, text="Next month, with other words.", new_line=True)
    now = idea("Now", platforms=("mastodon",))
    draft(now)
    broken = idea("Broken", platforms=("mastodon",))
    save_content(broken, "mastodon", "The link is gone.")

    assert [step["topic"] for step in review_steps.steps()] == [
        "Broken",
        "Now",
        "Later",
    ]
    assert rail_payload()["counts"]["review_ideas"] == 3


# --- one decision ----------------------------------------------------------------
def test_decide_approves_and_rejects_and_undo_brings_both_back():
    idea_id = idea()
    keep, drop = draft(idea_id), draft(idea_id, "bluesky")

    result = review_steps.decide(idea_id, [keep], [drop])

    assert result["approved"] == [keep] and result["rejected"] == [drop]
    assert result["skipped"] == [] and review_steps.steps() == []

    undone = review_steps.undo([keep, drop])

    assert undone == {"returned": [keep, drop], "kept": []}
    assert get_content(keep)["approved_at"] is None
    assert {d["id"] for d in review_steps.steps()[0]["drafts"]} == {keep, drop}
    assert events.latest("content.returned")["content_id"] == drop


def test_a_failing_draft_is_approved_only_on_purpose():
    idea_id = idea(platforms=("mastodon",))
    bad = save_content(idea_id, "mastodon", "No link here.")["id"]

    refused = review_steps.decide(idea_id, [bad])
    assert refused["approved"] == [] and refused["skipped"][0]["failed"] == ["link"]
    assert get_content(bad)["approved_at"] is None

    assert review_steps.decide(idea_id, [bad], anyway=[bad])["approved"] == [bad]


def test_decide_skips_what_is_not_waiting_and_goes_on():
    idea_id, other = idea("One"), idea("Two")
    replaced = draft(idea_id, text="Replaced meanwhile.")
    draft(idea_id, text="The operator's new words.")
    foreign = draft(other)
    good = draft(idea_id, "bluesky")

    result = review_steps.decide(idea_id, [replaced, foreign, good])

    assert result["approved"] == [good]
    assert [row["reason"] for row in result["skipped"]] == [
        review_steps.NOT_WAITING,
        review_steps.NOT_WAITING,
    ]
    with pytest.raises(ValueError):
        review_steps.decide(idea_id, [good], [good])


def test_undo_leaves_a_draft_that_is_posting_or_posted():
    idea_id = idea()
    posted, posting = draft(idea_id), draft(idea_id, "bluesky")
    publish(posted)
    approve_content(posting)
    assert claim_content_for_publish(posting) is not None

    assert review_steps.undo([posted, posting, "unknown"]) == {
        "returned": [],
        "kept": [posted, posting, "unknown"],
    }
    assert get_content(posted)["approved_at"] and get_content(posting)["approved_at"]


# --- text changes ----------------------------------------------------------------
def test_restore_brings_the_earlier_text_back_with_its_writer():
    idea_id = idea(platforms=("mastodon",))
    first = draft(idea_id, text="Written by the model.", provider="freellmapi")
    edited = draft(idea_id, text="Typed over it.", provider="operator", replaces=first)

    row = review_steps.restore_text(first, edited)

    assert row is not None and row["provider"] == "freellmapi"
    (step,) = review_steps.steps()
    assert step["drafts"][0]["body"].startswith("Written by the model.")
    assert step["drafts"][0]["ok"]  # its own earlier text does not count as a repeat
    assert review_steps.restore_text("missing", edited) is None


def test_the_routes(monkeypatch):
    idea_id = idea()
    one, two = draft(idea_id), draft(idea_id, "bluesky")
    client = TestClient(app)

    listed = client.get("/api/review/ideas").json()
    assert (listed["count"], listed["texts"]) == (1, 2)
    assert client.get("/api/review/ideas?idea_id=nope").json()["ideas"] == []

    body = {"idea_id": idea_id, "approve": [one], "reject": [two]}
    assert client.post("/api/review/decide", json=body).json()["approved"] == [one]
    both = {"idea_id": idea_id, "approve": [one], "reject": [one]}
    assert client.post("/api/review/decide", json=both).status_code == 422
    unknown = client.post("/api/review/decide", json={"idea_id": "nope"})
    assert unknown.status_code == 404
    undone = client.post("/api/review/undo", json={"content_ids": [one, two]}).json()
    assert undone["returned"] == [one, two]

    edit = client.put(
        f"/api/contents/{idea_id}/mastodon", json={"body": "New.", "replaces": one}
    ).json()
    back = client.post(f"/api/contents/{one}/restore", json={"replaces": edit["id"]})
    assert back.status_code == 201 and back.json()["body"].startswith("A post.")
    wrong = client.post(f"/api/contents/{one}/restore", json={"replaces": two})
    assert wrong.status_code == 422


def test_a_new_version_avoids_the_old_wording_and_reports_failure(monkeypatch):
    from autonomedia.web.routers import contents

    idea_id = idea()
    one, two = draft(idea_id), draft(idea_id, "bluesky")
    asked: dict[str, object] = {}

    async def fake(row, platform, **options):
        asked.update(options)
        raise RewriteError("the gateway said something private")

    monkeypatch.setattr(contents, "rerender_draft", fake)
    client = TestClient(app)
    url = f"/api/contents/{idea_id}/mastodon/rerender"

    failed = client.post(url, json={"replaces": one, "fresh": True})

    assert failed.status_code == 502 and "private" not in json.dumps(failed.json())
    assert asked == {"replaces": one, "avoid": [get_content(one)["body"]]}
    assert client.post(url, json={"replaces": two}).status_code == 422


def test_only_the_operator_decides():
    idea_id = idea()
    one = draft(idea_id)
    with pytest.raises(ActionError):
        actions.run(
            "review.decide", {"idea_id": idea_id, "approve": [one]}, origin="agent"
        )
    with pytest.raises(ActionError):
        actions.run("review.undo", {"content_ids": [one]}, origin="agent")
    assert actions.run("review.steps", {}, origin="agent")["count"] == 1


def _listed(client: TestClient, idea_id: str) -> dict:
    rows = client.get("/api/ideas").json()
    return next(row for row in rows if row["id"] == idea_id)


def test_the_ideas_page_asks_for_review_only_where_review_does():
    """0.59.2: the page counted drafts of paused ideas and dropped texts."""
    client = TestClient(app)
    waiting, paused, ready, off = idea("A"), idea("B"), idea("C"), idea("D", ("x",))
    draft(waiting)
    draft(paused)
    pause_idea(paused)
    approve_content(draft(ready))
    draft(ready, text="A spare.", new_line=True)  # an approved text is there already
    draft(off, "x")  # the platform is turned off

    assert [step["idea_id"] for step in review_steps.steps()] == [waiting]
    assert client.get("/api/ideas/summary").json()["needs_review"] == 1
    states = {key: _listed(client, key)["state"] for key in (waiting, paused, ready)}
    assert states == {waiting: "needs_review", paused: "paused", ready: "ready_to_post"}
    assert _listed(client, off)["state"] == "draft"
    marks = {row["platform"]: row for row in _listed(client, ready)["platform_states"]}
    assert marks["mastodon"]["stands"] == review_steps.STANDS_READY


def test_an_old_failure_does_not_mark_the_idea_for_ever():
    client = TestClient(app)
    idea_id = idea()
    approve_content(draft(idea_id))
    get_pool().execute("UPDATE ideas SET status = 'failed' WHERE id = ?", (idea_id,))
    get_pool().commit()
    assert _listed(client, idea_id)["state"] == "ready_to_post"

    # The newest text's own attempt failed: that is a failure to look at.
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id) "
        "SELECT idea_id, platform, 'failed', id FROM contents WHERE idea_id = ?",
        (idea_id,),
    )
    get_pool().commit()
    assert _listed(client, idea_id)["state"] == "failed"


def test_an_idea_without_a_usable_text_needs_a_draft():
    client = TestClient(app)
    empty, dropped = idea("A"), idea("B")
    reject_content(draft(dropped))
    assert _listed(client, empty)["state"] == "pending_rewrite"
    assert _listed(client, dropped)["state"] == "pending_rewrite"
