"""M26: the action registry and the first actions (spec M26S1)."""

from __future__ import annotations

import pytest

from autonomedia import actions
from autonomedia.actions import ActionError, Permission
from autonomedia.core import events
from autonomedia.core.database import (
    close_connection,
    get_idea,
    init_db,
    save_content,
    store_idea,
)


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "actions.db"))
    init_db()
    try:
        yield
    finally:
        close_connection()


def _run(name: str, origin: str = "agent", **params):
    return actions.run(name, params, origin=origin)


# --- the registry contract --------------------------------------------------------
def test_every_action_is_described_completely():
    listed = actions.describe()
    assert [item["name"] for item in listed] == sorted(actions.ACTIONS)
    for item in listed:
        assert item["summary"] and item["class"] in {p.value for p in Permission}
        for param in item["params"]:
            assert param["name"] and param["help"] and param["kind"]


def test_the_agent_origin_may_read_draft_suggest_and_write_articles_only():
    assert actions.ORIGINS["agent"] == {
        Permission.READ,
        Permission.DRAFT,
        Permission.SUGGEST,
        Permission.ARTICLES,
    }
    assert actions.ORIGINS["operator"] == set(Permission)


def test_a_second_action_with_the_same_name_is_refused():
    existing = actions.ACTIONS["ideas.list"]
    with pytest.raises(ValueError, match="twice"):
        actions.register(existing)


# --- refusal, validation, audit ---------------------------------------------------
def test_an_agent_cannot_approve_and_nothing_changes(db):
    idea_id = store_idea("t", "c", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft.")["id"]

    with pytest.raises(ActionError) as refused:
        _run("drafts.approve", content_id=content_id)

    assert refused.value.code == "refused"
    assert _run("ideas.get", idea_id=idea_id)["drafts"][0]["approved_at"] is None
    assert events.recent(10, kinds=["action.run"]) == []


def test_the_operator_can_approve_and_it_is_recorded(db):
    idea_id = store_idea("t", "c", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft.")["id"]

    result = _run("drafts.approve", origin="operator", content_id=content_id)

    assert result["draft"]["approved_at"] is not None
    [event] = events.recent(10, kinds=["action.run"])
    assert event["data"] == {
        "action": "drafts.approve",
        "origin": "operator",
        "params": ["content_id"],
    }


def test_reads_record_nothing(db):
    _run("ideas.list")
    _run("queue.show")
    assert events.recent(10, kinds=["action.run"]) == []


@pytest.mark.parametrize(
    ("name", "params", "message"),
    [
        ("no.such", {}, "no action named"),
        ("ideas.list", {"colour": "red"}, "no parameter colour"),
        ("ideas.get", {}, "needs idea_id"),
        ("ideas.list", {"limit": "many"}, "whole number"),
        ("ideas.list", {"archived": "maybe"}, "true or false"),
        (
            "ideas.create",
            {"topic": "t", "content": "c", "platforms": ["myspace"]},
            "unknown platform",
        ),
        ("drafts.list", {"state": "sideways"}, "unknown content state"),
    ],
)
def test_invalid_input_is_refused_as_invalid(db, name, params, message):
    with pytest.raises(ActionError, match=message) as caught:
        actions.run(name, params, origin="agent")
    assert caught.value.code == "invalid"


def test_values_are_coerced_from_text(db):
    store_idea("a", "c", ["mastodon"])
    store_idea("b", "c", ["mastodon"])
    assert _run("ideas.list", limit="1")["count"] == 1
    created = _run(
        "ideas.create", topic="t", content="c", platforms="mastodon, bluesky"
    )
    assert created["idea"]["platforms"] == ["mastodon", "bluesky"]


def test_an_unknown_id_is_not_found(db):
    with pytest.raises(ActionError) as caught:
        _run("ideas.get", idea_id="missing")
    assert caught.value.code == "not_found"
    with pytest.raises(ActionError) as caught:
        _run("drafts.reject", origin="operator", content_id="missing")
    assert caught.value.code == "not_found"


# --- each first action on a temp database -----------------------------------------
def test_ideas_create_then_list_and_get(db):
    created = _run(
        "ideas.create",
        topic="Launch",
        content="We launch today.",
        platforms=["mastodon"],
        kind="recurring",
        cooldown_hours=24,
    )["idea"]

    assert set(created) == {"id", "topic", "platforms"}  # what the next step needs
    whole = _run("ideas.get", idea_id=created["id"])["idea"]
    assert whole["kind"] == "recurring" and whole["cooldown_hours"] == 24
    assert [i["id"] for i in _run("ideas.list")["ideas"]] == [created["id"]]
    assert _run("ideas.get", idea_id=created["id"])["drafts"] == []
    [event] = events.recent(10, kinds=["action.run"])
    assert event["data"]["origin"] == "agent"


def test_drafts_generate_writes_template_drafts_with_ai_off(db, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_LLM", "off")
    idea_id = store_idea("Launch", "We launch today.", ["mastodon"])

    report = _run("drafts.generate", idea_ids=[idea_id])["report"]

    assert report["created"] == 1
    [draft] = _run("drafts.list", idea_id=idea_id)["drafts"]
    assert draft["platform"] == "mastodon" and draft["state"]


def test_the_read_actions_answer_on_an_empty_database(db):
    assert _run("queue.show")["next"] is None
    assert "counts" in _run("queue.show")
    assert "rows" in _run("queue.show", rows=True)
    assert isinstance(_run("stats.show"), dict)
    assert _run("alerts.list")["count"] >= 0
    assert _run("review.list")["drafts"] == []
    assert isinstance(_run("reserve.status"), dict)
    assert _run("brands.list")["brands"] == []
    assert isinstance(_run("settings.list"), dict)


def test_drafts_reject_refuses_a_published_draft_as_conflict(db, monkeypatch):
    from autonomedia.core.database import ContentNotRejectable

    def published(_content_id):
        raise ContentNotRejectable("it was published; it is history")

    monkeypatch.setattr("autonomedia.core.database.reject_content", published)
    with pytest.raises(ActionError) as caught:
        _run("drafts.reject", origin="operator", content_id="x")
    assert caught.value.code == "conflict"


def test_settings_set_is_operator_only_and_validated(db):
    with pytest.raises(ActionError) as refused:
        _run("settings.set", key="scheduler_mode", value="live")
    assert refused.value.code == "refused"

    saved = _run("settings.set", origin="operator", key="scheduler_mode", value="dry")
    assert saved == {"saved": {"scheduler_mode": "dry"}}
    with pytest.raises(ActionError) as caught:
        _run("settings.set", origin="operator", key="no_such_setting", value="1")
    assert caught.value.code == "not_found"
    with pytest.raises(ActionError) as caught:
        _run("settings.set", origin="operator", key="scheduler_mode", value="maybe")
    assert caught.value.code == "invalid"


def test_results_are_plain_json(db):
    idea_id = store_idea("t", "c", ["mastodon"])
    assert get_idea(idea_id) is not None
    import json

    for name, params in [
        ("queue.show", {"rows": True}),
        ("stats.show", {}),
        ("ideas.get", {"idea_id": idea_id}),
    ]:
        result = _run(name, **params)
        assert json.loads(json.dumps(result)) == result


def test_a_refused_attempt_is_recorded(db):
    """Audit v3.0 C8: refusals leave a trace, with names, never values."""
    with pytest.raises(ActionError):
        _run("drafts.approve", content_id="secret-id")

    [event] = events.recent(10, kinds=["action.refused"])
    assert event["data"] == {
        "action": "drafts.approve",
        "origin": "agent",
        "params": ["content_id"],
        "by": "class",
    }
    assert "secret-id" not in str(event)
