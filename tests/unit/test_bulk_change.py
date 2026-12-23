"""M38S2: one change to several ideas, and one exact undo.

* Every kind of change reaches every idea; an unknown id changes nothing.
* The undo gives approvals back that a removed platform had withdrawn, but
  never over a later edit, a rejection or a newer draft.
* Only the last change can be undone, once; agents get no undo and cannot
  change whether posts carry ``#ad``.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.core.database import (
    approve_content,
    bulk,
    change_ideas,
    close_connection,
    edit_idea,
    get_category,
    get_content,
    get_idea,
    get_pool,
    init_db,
    reject_content,
    save_content,
    store_idea,
    undo_change,
)
from autonomedia.core.database.bulk import UndoGone
from autonomedia.core.targets import idea_targets
from autonomedia.web.main import app

AD, PLAIN = "RefLink", "idea"


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "bulk.db"))
    init_db()
    try:
        yield
    finally:
        close_connection()


@pytest.fixture
def client():
    with TestClient(app) as found:
        yield found


def idea(topic: str = "One", platforms=("mastodon", "x"), **fields) -> str:
    return store_idea(topic, f"Words of {topic}.", list(platforms), **fields)


def draft(idea_id: str, platform: str = "x", spec: str = "v1") -> str:
    return save_content(idea_id, platform, "Words.", spec)["id"]


def fields(idea_id: str) -> dict:
    row = get_idea(idea_id)
    assert row
    return {name: row[name] for name in bulk._FIELDS}


def test_a_change_reaches_every_idea_and_undo_is_exact(client) -> None:
    ids = [idea("One"), idea("Two", ["x"], cooldown_hours=24, kind="recurring")]
    before = [fields(i) for i in ids]
    answer = client.post(
        "/api/ideas/bulk",
        json={
            "idea_ids": ids,
            "category": AD,
            "frequency": {"kind": "recurring", "every_days": 14, "lifetime_days": 90},
            "add_platforms": ["bluesky"],
            "remove_platforms": ["x"],
            "paused": True,
        },
    ).json()
    assert answer["changed"] == ids
    for idea_id, targets in zip(
        ids, (["mastodon", "bluesky"], ["bluesky"]), strict=True
    ):
        row = get_idea(idea_id)
        assert row and row["type"] == AD and row["paused_at"]
        assert (row["kind"], row["cooldown_hours"], row["lifetime_days"]) == (
            "recurring",
            336,
            90,
        )
        assert idea_targets(row["platforms"]) == targets
    undo = {"undo": answer["undo"]}
    assert client.post("/api/ideas/bulk/undo", json=undo).json() == {"restored": ids}
    assert [fields(i) for i in ids] == before
    assert client.post("/api/ideas/bulk/undo", json=undo).status_code == 409


def test_follow_gives_the_categorys_rhythm() -> None:
    own = idea(kind="recurring", cooldown_hours=168)
    change_ideas([own], follow=True)
    row, category = get_idea(own), get_category(PLAIN)
    assert row and category and not row["own_frequency"]
    assert row["cooldown_hours"] == category["cooldown_hours"]


def test_archive_and_back() -> None:
    ids = [idea("One"), idea("Two")]
    undo = change_ideas(ids, archived=True)["undo"]
    assert all((get_idea(i) or {})["archived_at"] for i in ids)
    undo_change(undo)
    assert not any((get_idea(i) or {})["archived_at"] for i in ids)


def test_an_unknown_idea_or_input_changes_nothing(client) -> None:
    known = idea()
    before = fields(known)

    def status(**body) -> int:
        body = {"idea_ids": [known], **body}
        return client.post("/api/ideas/bulk", json=body).status_code

    assert status(idea_ids=[known, "nope"], paused=True) == 404
    assert status(category="nope") == 422
    assert status(add_platforms=["nope"]) == 422
    assert status(add_platforms=["x"], remove_platforms=["x"]) == 422
    assert status(idea_ids=[]) == 422
    assert fields(known) == before


def test_a_failure_half_way_is_taken_back(monkeypatch) -> None:
    ids = [idea("One"), idea("Two")]
    before = [fields(i) for i in ids]
    real = bulk.pause_idea

    def failing(idea_id: str):
        if idea_id == ids[1]:
            raise RuntimeError("disk full")
        return real(idea_id)

    monkeypatch.setattr(bulk, "pause_idea", failing)
    with pytest.raises(RuntimeError):
        change_ideas(ids, remove_platforms=["x"], paused=True)
    assert [fields(i) for i in ids] == before


def _withdrawn() -> tuple[str, str, str]:
    idea_id = idea()
    content = draft(idea_id)
    approve_content(content)
    undo = change_ideas([idea_id], remove_platforms=["x"])["undo"]
    assert (get_content(content) or {})["approved_at"] is None
    return idea_id, content, undo


def test_undo_gives_a_withdrawn_approval_back() -> None:
    idea_id = idea()
    content = draft(idea_id)
    approve_content(content)
    before = "2026-12-01 10:00:00"
    get_pool().execute("UPDATE ideas SET approved_at = ?", (before,))
    get_pool().commit()
    undo = change_ideas([idea_id], remove_platforms=["x"])["undo"]
    assert (get_content(content) or {})["approved_at"] is None
    undo_change(undo)
    assert (get_content(content) or {})["approved_at"]
    assert (get_idea(idea_id) or {})["approved_at"] == before
    assert (get_idea(idea_id) or {})["status"] == "ready_to_post"


def test_undo_never_approves_a_rejected_or_replaced_draft() -> None:
    _, rejected, undo = _withdrawn()
    reject_content(rejected)
    undo_change(undo)
    assert (get_content(rejected) or {})["approved_at"] is None
    idea_id, replaced, undo = _withdrawn()
    newer = draft(idea_id, spec="v2")
    undo_change(undo)
    assert not any((get_content(c) or {})["approved_at"] for c in (replaced, newer))


def test_undo_keeps_a_later_edit_and_only_the_last_change_counts() -> None:
    idea_id = idea()
    first = change_ideas([idea_id], paused=True)["undo"]
    second = change_ideas([idea_id], category=AD, add_platforms=["bluesky"])["undo"]
    with pytest.raises(UndoGone):
        undo_change(first)
    edit_idea(idea_id, category="SelfPromotion")
    undo_change(second)
    row = get_idea(idea_id)
    assert row and row["type"] == "SelfPromotion"
    assert idea_targets(row["platforms"]) == ["mastodon", "x"]


def test_a_new_ad_rule_names_the_drafts_written_before(client) -> None:
    with_draft, without = idea("One"), idea("Two")
    draft(with_draft)
    body = {"idea_ids": [with_draft, without], "category": AD}
    assert client.post("/api/ideas/bulk", json=body).json()["outdated"] == [
        {"idea_id": with_draft, "topic": "One", "platforms": ["x"]}
    ]
    assert client.post("/api/ideas/bulk", json=body).json()["outdated"] == []


def test_the_action_for_agents() -> None:
    ids = [idea("One"), idea("Two")]

    def run(origin: str = "agent", **params):
        return actions.run("ideas.change", {"idea_ids": ids, **params}, origin=origin)

    with pytest.raises(ActionError, match="settings permission"):
        run(paused=True)
    with pytest.raises(ActionError, match="operator only"):
        run(origin="chat", category=AD)
    result = run(origin="operator", category=AD, every_days=28)
    assert result["changed"] == ids and "undo" not in result
    assert (get_idea(ids[0]) or {})["cooldown_hours"] == 672
    for wrong in (
        {"kind": "often"},
        {"kind": "recurring"},
        {"every_days": 0},
        {"every_days": 7, "follow_category": True},
        {"add_platforms": ["x"], "remove_platforms": ["x"]},
        {"category": "nope"},
        {"idea_ids": ["nope"]},
        {"idea_ids": []},
    ):
        with pytest.raises(ActionError):
            run(origin="operator", **wrong)


def test_every_change_leaves_a_trace() -> None:
    idea_id = idea()
    undo_change(change_ideas([idea_id], archived=True)["undo"])
    kinds = [r["kind"] for r in get_pool().execute("SELECT kind FROM events")]
    assert "idea.archived" in kinds and "idea.change_undone" in kinds
