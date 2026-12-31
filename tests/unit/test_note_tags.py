"""M45S2: finding notes again, by words and by the operator's own tags."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.core.database import (
    TAG_MAX_CHARS,
    TAGS_MAX,
    BadNote,
    UnknownNote,
    add_note,
    delete_note,
    drop_note,
    get_note,
    get_pool,
    init_db,
    list_notes,
    set_tags,
    set_whose,
)
from autonomedia.web.app import app


@pytest.fixture(autouse=True)
def db():
    init_db()


def keep(text: str, *tags: str) -> str:
    note_id = add_note(text)["id"]
    if tags:
        set_tags(note_id, list(tags))
    return note_id


def found(**search) -> list[str]:
    return [note["id"] for note in list_notes(**search)["notes"]]


def test_search_needs_every_word_and_ignores_case_and_accents():
    dune = keep("Dune: no story left. İstanbul, güneş ve ışık")
    keep("A client asked about vesting")
    for q in ("dune", "STORY dune", "istanbul", "ISTANBUL", "gunes", "isik", "IŞIK"):
        assert found(q=q) == [dune], q
    assert found(q="dune vesting") == []
    assert len(found(q="  ")) == 2


def test_search_reads_other_peoples_words_and_tags():
    note_id = keep("a long quoted text")
    set_whose(note_id, "theirs")
    assert found(q="quoted") == [note_id]
    set_tags(note_id, ["Cinema"])
    assert found(q="cinema") == [note_id]


def test_a_search_is_taken_literally():
    percent = keep("100% sure")
    keep("100 days")
    assert found(q="100%") == [percent]
    assert found(q="_") == []


def test_counts_follow_the_search_and_tags_do_not():
    first, second = keep("Dune one", "film"), keep("Dune two")
    keep("other", "work")
    drop_note(second)
    answer = list_notes(q="dune")
    assert [note["id"] for note in answer["notes"]] == [first]
    assert answer["counts"] == {"open": 1, "used": 0, "dropped": 1}
    assert answer["tags"] == [{"tag": "film", "notes": 1}, {"tag": "work", "notes": 1}]


def test_tags_are_cleaned_and_one_spelling_is_kept():
    first = keep("one", " #Dune ", "dune", "long  tail", "", ",")
    assert get_note(first)["tags"] == ["Dune", "long tail"]
    second = keep("two", "DUNE")
    assert get_note(second)["tags"] == ["Dune"]
    assert set(found(tag="dune")) == {first, second}
    assert set_tags(first, [])["tags"] == []
    assert found(tag="Dune") == [second]


def test_too_many_or_too_long_tags_change_nothing():
    note_id = keep("one", "kept")
    with pytest.raises(BadNote):
        set_tags(note_id, ["x" * (TAG_MAX_CHARS + 1)])
    with pytest.raises(BadNote):
        set_tags(note_id, [f"t{n}" for n in range(TAGS_MAX + 1)])
    with pytest.raises(UnknownNote):
        set_tags("nope", ["x"])
    assert get_note(note_id)["tags"] == ["kept"]


def test_deleting_a_note_for_good_takes_its_tags():
    note_id = keep("one", "gone")
    drop_note(note_id)
    delete_note(note_id)
    assert get_pool().execute("SELECT COUNT(*) FROM note_tags").fetchone()[0] == 0


def test_the_page_and_the_command_line_do_the_same():
    note_id = keep("Dune")
    with TestClient(app) as client:
        answer = client.put(f"/api/notes/{note_id}/tags", json={"tags": ["Film"]})
        assert answer.json()["tags"] == ["Film"]
        url = "/api/notes"
        assert len(client.get(url, params={"q": "dun"}).json()["notes"]) == 1
        assert client.get(url, params={"tag": "work"}).json()["notes"] == []
        assert client.put(f"{url}/nope/tags", json={"tags": []}).status_code == 404
        long = {"tags": ["x" * 99]}
        assert client.put(f"{url}/{note_id}/tags", json=long).status_code == 422
    done = actions.run(
        "notes.tag", {"note_id": note_id, "tags": ["Film", "Work"]}, origin="operator"
    )
    assert done["note"]["tags"] == ["Film", "Work"]
    assert (
        len(actions.run("notes.list", {"tag": "work"}, origin="operator")["notes"]) == 1
    )


def test_an_agent_may_not_read_or_tag_notes():
    note_id = keep("private")
    for name, params in (("notes.tag", {"note_id": note_id}), ("notes.list", {})):
        with pytest.raises(ActionError) as refused:
            actions.run(name, params, origin="agent")
        assert refused.value.code == "refused"


def test_a_new_note_with_a_refused_tag_is_not_kept():
    with TestClient(app) as client:
        kept = client.post("/api/notes", json={"text": "a", "tags": ["#Film", " "]})
        assert kept.json()["tags"] == ["Film"]
        refused = client.post("/api/notes", json={"text": "b", "tags": ["x" * 99]})
        assert refused.status_code == 422
    assert len(found()) == 1


def test_the_page_names_its_icons_and_they_are_there():
    with TestClient(app) as client:
        page = client.get("/").text
        for icon in ("/static/icon.svg", "/static/icon-180.png"):
            assert icon in page
            assert client.get(icon).status_code == 200
