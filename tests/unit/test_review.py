"""P4.3: the review queue, rejecting a draft, and approving all passing.

* The queue holds every live draft of a live idea with its checks and the
  pair's last published post; recurring ideas first.
* Reject (schema v7) keeps the draft, clears its approval, reads archived,
  leaves the queue and the reserve count, and is undone by approving it.
* Approve all passing approves an idea's drafts whose checks all pass.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia import reserve, review
from autonomedia.core import events
from autonomedia.core.config import registry
from autonomedia.core.content_state import ARCHIVED, content_state
from autonomedia.core.database import (
    ContentNotRejectable,
    approve_content,
    archive_idea,
    claim_content_for_publish,
    close_connection,
    finish_publish_attempt,
    get_content,
    get_pool,
    init_db,
    reject_content,
    save_content,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.core.status import PUBLISHED
from autonomedia.scheduler import schedule_view
from autonomedia.web.main import app

LINK = "https://start.example.com/page"


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "review.db"))
    init_db()
    registry.save({"variant_reserve": 2})
    try:
        yield
    finally:
        close_connection()


def idea(kind: str = RECURRING, platforms=("mastodon", "bluesky")) -> str:
    idea_id = store_idea("Ref", "Base content.", list(platforms), kind=kind)
    get_pool().execute("UPDATE ideas SET link_url = ? WHERE id = ?", (LINK, idea_id))
    get_pool().commit()
    return idea_id


def publish(content_id: str) -> None:
    approve_content(content_id)
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, PUBLISHED, url="https://m/@o/1")


# --- the queue -------------------------------------------------------------------
def test_the_queue_holds_drafts_with_checks_and_the_last_post(db):
    idea_id = idea()
    spent = save_content(idea_id, "mastodon", f"The post that went out. {LINK}")["id"]
    publish(spent)
    fresh = save_content(
        idea_id, "mastodon", f"A new angle, worded anew. {LINK}", new_line=True
    )["id"]
    approved = save_content(idea_id, "bluesky", f"Already approved. {LINK}")["id"]
    approve_content(approved)

    items = review.queue()

    assert [item["id"] for item in items] == [fresh]
    (item,) = items
    assert item["ok"] is True
    assert [c["name"] for c in item["checks"]] == [
        "link",
        "brands",
        "mentions",
        "limit",
        "ending",
        "fresh",
    ]
    assert item["last_published"].startswith("The post that went out")
    assert item["idea_kind"] == RECURRING


def test_recurring_ideas_come_first_and_archived_ideas_never(db):
    plain = idea(kind="one_shot", platforms=("mastodon",))
    save_content(plain, "mastodon", f"One-shot draft. {LINK}")
    gone = idea(platforms=("mastodon",))
    save_content(gone, "mastodon", f"Archived draft. {LINK}")
    archive_idea(gone)
    first = idea(platforms=("mastodon",))
    save_content(first, "mastodon", f"Recurring draft. {LINK}")

    assert [item["idea_id"] for item in review.queue()] == [first, plain]


# --- reject ----------------------------------------------------------------------
def test_reject_keeps_the_draft_and_takes_it_out_of_queue_and_reserve(db):
    idea_id = idea(platforms=("mastodon",))
    draft = save_content(idea_id, "mastodon", f"Not good enough. {LINK}")["id"]
    assert reserve.needs()[0]["have"] == 1

    row = reject_content(draft)

    assert row is not None and row["rejected_at"] and row["approved_at"] is None
    assert content_state(get_content(draft)) == ARCHIVED
    assert review.queue() == []
    assert reserve.needs()[0]["have"] == 0  # the reserve writes a replacement
    assert events.latest("content.rejected")["content_id"] == draft


def test_approving_a_rejected_draft_undoes_the_rejection(db):
    idea_id = idea(platforms=("mastodon",))
    draft = save_content(idea_id, "mastodon", f"Second thoughts. {LINK}")["id"]
    reject_content(draft)
    approve_content(draft)
    assert get_content(draft)["rejected_at"] is None
    assert draft in {
        row["content_id"] for row in schedule_view(check_session=False)["rows"]
    }


def test_a_published_draft_cannot_be_rejected(db):
    idea_id = idea(platforms=("mastodon",))
    draft = save_content(idea_id, "mastodon", f"Went out. {LINK}")["id"]
    publish(draft)
    with pytest.raises(ContentNotRejectable):
        reject_content(draft)
    assert reject_content("missing") is None


def test_a_rejected_approved_row_never_enters_the_queue(db):
    idea_id = idea(platforms=("mastodon",))
    draft = save_content(idea_id, "mastodon", f"Approved then rejected. {LINK}")["id"]
    approve_content(draft)
    get_pool().execute(
        "UPDATE contents SET rejected_at = CURRENT_TIMESTAMP WHERE id = ?", (draft,)
    )
    get_pool().commit()  # even with a stale approval left on it
    assert schedule_view(check_session=False)["rows"] == []


# --- approve all passing ---------------------------------------------------------
def test_approve_passing_approves_only_drafts_whose_checks_pass(db):
    idea_id = idea()
    good = save_content(idea_id, "mastodon", f"A clean post. {LINK}")["id"]
    bad = save_content(idea_id, "bluesky", "This one lost its link.")["id"]

    result = review.approve_passing(idea_id)

    assert result["approved"] == [good]
    assert result["skipped"] == [{"id": bad, "platform": "bluesky", "failed": ["link"]}]
    assert get_content(good)["approved_at"] and not get_content(bad)["approved_at"]


# --- surfaces --------------------------------------------------------------------
def test_the_review_api_lists_rejects_and_approves_passing(db):
    idea_id = idea()
    good = save_content(idea_id, "mastodon", f"A clean post. {LINK}")["id"]
    bad = save_content(idea_id, "bluesky", "No link.")["id"]
    client = TestClient(app)

    listed = client.get("/api/review").json()
    assert listed["count"] == 2
    assert client.get(f"/api/review?idea_id={idea_id}").json()["count"] == 2

    rejected = client.post(f"/api/contents/{bad}/reject")
    assert rejected.status_code == 200 and rejected.json()["state"] == ARCHIVED
    assert client.post("/api/contents/nope/reject").status_code == 404

    passed = client.post(f"/api/ideas/{idea_id}/approve-passing").json()
    assert passed["approved"] == [good] and passed["skipped"] == []
    assert client.post("/api/ideas/nope/approve-passing").status_code == 404
    assert client.get("/api/review").json()["count"] == 0

    publish(good)
    assert client.post(f"/api/contents/{good}/reject").status_code == 409


def test_the_cli_lists_rejects_and_approves_passing(db, capsys, monkeypatch):
    from autonomedia.cli import main as cli_main
    from autonomedia.cli.main import main

    # main() reads the operator's .env into the environment; keep it out.
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    idea_id = idea()
    good = save_content(idea_id, "mastodon", f"A clean post. {LINK}")["id"]
    bad = save_content(idea_id, "bluesky", "No link.")["id"]

    main(["review"])
    main(["reject", bad])
    main(["approve-passing", idea_id])
    main(["review"])

    out = capsys.readouterr().out
    assert "2 draft(s) awaiting review" in out
    assert "FAIL link" in out
    assert f"{bad}: rejected" in out
    assert "approved 1, skipped 0" in out
    assert out.rstrip().endswith("0 draft(s) awaiting review")
    assert get_content(good)["approved_at"]
