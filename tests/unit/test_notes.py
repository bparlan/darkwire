"""M41S1: notes, private thoughts that can become ideas.

* A note is kept as typed; its state follows from the ideas made of it.
* One note makes one idea at a time; the insert and the check are one step.
* Agents, MCP and Chat cannot run a note action; no event or log holds a text;
  no model is asked while a note is a note.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions
from autonomedia.actions import ActionError, Permission
from autonomedia.ai import freellmapi
from autonomedia.chat import converse
from autonomedia.core import events
from autonomedia.core.database import (
    NOTE_MAX_CHARS,
    archive_idea,
    get_idea,
    get_ideas_by_status,
    get_pool,
    record_post,
    unarchive_idea,
)
from autonomedia.mcp_server import server
from autonomedia.web.app import app

SECRET = "  Müşteri sordu: zebra-canary?\n\nWhy now  "


@pytest.fixture
def client():
    with TestClient(app) as made:
        yield made


def _keep(client, text="A thought") -> str:
    answer = client.post("/api/notes", json={"text": text})
    assert answer.status_code == 201
    return answer.json()["id"]


def _idea(client, note_id):
    return client.post(
        "/api/ideas",
        json={
            "topic": "T",
            "content": "C",
            "platforms": ["mastodon"],
            "source_note_id": note_id,
        },
    )


def _state(client, note_id) -> str:
    return client.get(f"/api/notes/{note_id}").json()["state"]


# --- keep, edit, drop ----------------------------------------------------------------
def test_a_note_is_kept_exactly_as_typed(client):
    note = client.get(f"/api/notes/{_keep(client, SECRET)}").json()
    assert note["text"] == SECRET
    assert (note["state"], note["source"]) == ("open", "dashboard")
    assert note["idea_id"] is None and note["edited_at"] is None


@pytest.mark.parametrize("text", ["", " \n ", "x" * (NOTE_MAX_CHARS + 1)])
def test_an_empty_or_too_long_note_is_refused(client, text):
    assert client.post("/api/notes", json={"text": text}).status_code == 422
    kept = _keep(client, "x" * NOTE_MAX_CHARS)
    assert client.patch(f"/api/notes/{kept}", json={"text": text}).status_code == 422
    assert client.get(f"/api/notes/{kept}").json()["text"] == "x" * NOTE_MAX_CHARS


def test_notes_are_listed_newest_first_with_counts(client):
    ids = [_keep(client, f"note {n}") for n in range(3)]
    client.post(f"/api/notes/{ids[0]}/drop")
    listed = client.get("/api/notes").json()
    assert [note["id"] for note in listed["notes"]] == [ids[2], ids[1]]
    assert listed["counts"] == {"open": 2, "used": 0, "dropped": 1}
    assert client.get("/api/notes?show=sideways").status_code == 422


def test_drop_restore_and_delete_for_good(client):
    note = _keep(client)
    assert client.delete(f"/api/notes/{note}").status_code == 409  # drop it first
    assert client.post(f"/api/notes/{note}/drop").json()["state"] == "dropped"
    assert client.patch(f"/api/notes/{note}", json={"text": "x"}).status_code == 409
    assert _idea(client, note).status_code == 409
    assert client.post(f"/api/notes/{note}/restore").json()["state"] == "open"
    client.post(f"/api/notes/{note}/drop")
    assert client.delete(f"/api/notes/{note}").status_code == 204
    assert client.get(f"/api/notes/{note}").status_code == 404


def test_an_unknown_note_is_not_found(client):
    assert client.patch("/api/notes/no", json={"text": "x"}).status_code == 404
    assert client.delete("/api/notes/no").status_code == 404
    for act in ("drop", "restore"):
        assert client.post(f"/api/notes/no/{act}").status_code == 404


# --- a note becomes an idea --------------------------------------------------
def test_an_idea_uses_its_note_and_undo_opens_it_again(client):
    note = _keep(client)
    idea = _idea(client, note).json()["idea_id"]
    assert get_idea(idea)["source_note_id"] == note
    shown = client.get(f"/api/notes/{note}").json()
    assert (shown["state"], shown["idea_id"], shown["idea_topic"]) == (
        "used",
        idea,
        "T",
    )

    for refused in (
        client.patch(f"/api/notes/{note}", json={"text": "x"}),
        client.post(f"/api/notes/{note}/drop"),
        client.delete(f"/api/notes/{note}"),
        _idea(client, note),
    ):
        assert refused.status_code == 409

    archive_idea(idea)  # what Undo does
    assert _state(client, note) == "open"
    unarchive_idea(idea)
    assert _state(client, note) == "used"


def test_a_note_whose_idea_was_posted_stays_used(client):
    note = _keep(client)
    idea = _idea(client, note).json()["idea_id"]
    record_post(idea, "mastodon", success=False, error="boom")
    archive_idea(idea)
    assert _state(client, note) == "open"  # nothing went out
    record_post(idea, "mastodon", success=True)
    assert _state(client, note) == "used"


def test_an_unknown_note_makes_no_idea(client):
    assert _idea(client, "no").status_code == 422
    assert get_ideas_by_status(limit=None) == []


def test_deleting_a_note_keeps_the_archived_idea_made_from_it(client):
    note = _keep(client)
    idea = _idea(client, note).json()["idea_id"]
    archive_idea(idea)
    client.post(f"/api/notes/{note}/drop")
    assert client.delete(f"/api/notes/{note}").status_code == 204
    assert get_idea(idea)["source_note_id"] is None


def test_two_requests_at_once_make_one_idea(client):
    note = _keep(client)
    with ThreadPoolExecutor(8) as pool:
        codes = sorted(
            answer.status_code
            for answer in pool.map(lambda _: _idea(client, note), range(8))
        )
    assert codes == [201, *[409] * 7]
    assert len(get_ideas_by_status(limit=None)) == 1


# --- private ----------------------------------------------------------------
NOTE_ACTIONS = {name for name in actions.ACTIONS if name.startswith("notes.")}


def test_only_the_operator_may_run_a_note_action(client):
    note = _keep(client, SECRET)
    assert {
        f"notes.{act}" for act in ("list", "add", "edit", "tag", "drop", "restore")
    } == NOTE_ACTIONS
    for name in NOTE_ACTIONS:
        assert actions.ACTIONS[name].cls is Permission.PRIVATE
        for origin in actions.ORIGINS.keys() - {"operator"}:
            with pytest.raises(ActionError) as refused:
                actions.run(name, {"note_id": note, "text": "x"}, origin=origin)
            assert refused.value.code == "refused"
    assert not [tool.name for tool in server.tools() if "note" in tool.name]
    assert converse.ORIGIN in actions.ORIGINS


def test_the_operator_runs_them_from_the_cli():
    def run(name, **params):
        return actions.run(name, params, origin="operator")

    note = run("notes.add", text="From the shell")["note"]
    assert note["source"] == "cli"
    assert (
        run("notes.edit", note_id=note["id"], text="Better")["note"]["text"] == "Better"
    )
    assert run("notes.drop", note_id=note["id"])["note"]["state"] == "dropped"
    assert run("notes.list", state="dropped")["counts"]["dropped"] == 1
    assert run("notes.restore", note_id=note["id"])["note"]["state"] == "open"
    for name, params, code in (
        ("notes.add", {"text": " "}, "invalid"),
        ("notes.list", {"state": "x"}, "invalid"),
        ("notes.drop", {"note_id": "no"}, "not_found"),
    ):
        with pytest.raises(ActionError) as caught:
            run(name, **params)
        assert caught.value.code == code
    run("notes.drop", note_id=note["id"])
    with pytest.raises(ActionError) as caught:
        run("notes.edit", note_id=note["id"], text="x")
    assert caught.value.code == "conflict"


def test_an_agent_cannot_name_a_note_when_it_creates_an_idea():
    names = {param.name for param in actions.ACTIONS["ideas.create"].params}
    assert "source_note_id" not in names


def test_no_event_log_or_model_sees_the_text(client, monkeypatch, caplog):
    asked: list[object] = []
    monkeypatch.setenv("AUTONOMEDIA_LLM", "on")
    monkeypatch.setenv("FREELLMAPI_API_KEY", "test-key")
    monkeypatch.setattr(freellmapi, "_client", lambda: asked.append(1))
    caplog.set_level(logging.DEBUG)

    note = _keep(client, SECRET)
    client.patch(f"/api/notes/{note}", json={"text": SECRET + " zebra-canary"})
    client.post(f"/api/notes/{note}/drop")
    client.post(f"/api/notes/{note}/restore")
    client.post(f"/api/notes/{note}/drop")
    client.delete(f"/api/notes/{note}")

    assert asked == []
    rows = [dict(row) for row in get_pool().execute("SELECT * FROM events")]
    kinds = [row["kind"] for row in rows if row["kind"].startswith("note.")]
    assert kinds == [
        "note.added", "note.dropped", "note.restored", "note.dropped", "note.deleted",
    ]  # fmt: skip
    assert "zebra-canary" not in json.dumps(rows)
    assert "zebra-canary" not in "".join(
        record.getMessage() for record in caplog.records
    )
    assert "zebra-canary" not in json.dumps([str(r.__dict__) for r in caplog.records])
    assert events.recent(5, kinds=["note.added"])[0]["data"]["note_id"] == note
