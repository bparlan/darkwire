"""M43S1: articles for the operator's website.

* Every saved text is kept; a save names the version it changes.
* An exported file, read back, is the same article; what cannot be read is
  refused with its line and what is not kept is named.
* An article is private: an agent sees its own and the opened ones, Chat none,
  and no event or log has a word of it.
"""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.ai import freellmapi
from autonomedia.articles import file, write
from autonomedia.articles.fields import BadArticle, clean, name_from
from autonomedia.chat import converse
from autonomedia.core import events
from autonomedia.core.database import add_note, get_pool
from autonomedia.mcp_server import server
from autonomedia.web.app import app

SECRET = "zebra-canary"
FULL = {
    "title": 'Say "hi": a #1 story',
    "name": "say-hi",
    "description": "It's one line, with commas: and [brackets].",
    "lang": "en",
    "section": "essays",
    "series": "first-steps",
    "translation_of": "merhaba-de",
    "image": "/pictures/hi.webp",
    "categories": ["english", "culture/web"],
    "tags": ["media literacy", "a, b", "true", "Müşteri", "it's"],
    "body": "First.\n\n---\n\ntitle: not a header\n\n```\n# code\n```",
}


@pytest.fixture
def client():
    with TestClient(app) as made:
        yield made


def _new(client, **fields) -> dict:
    answer = client.post("/api/articles", json={"title": "A title", **fields})
    assert answer.status_code == 201, answer.text
    return answer.json()


def _save(client, article, **fields):
    return client.put(
        f"/api/articles/{article['id']}", json={"version": article["version"], **fields}
    )


# --- fields --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("Zamanın Akışını Algılamak", "zamanin-akisini-algilamak"),
        ("İstanbul'da ÇĞÖŞÜ I", "istanbulda-cgosu-i"),
        ("Don’t  panic!", "dont-panic"),
        ("日本", ""),
        ("word " * 40, "-".join(["word"] * 16)),
        ("x" * 200, "x" * 80),
    ],
)
def test_a_name_is_made_from_the_title(title, name):
    assert name_from(title) == name


@pytest.mark.parametrize(
    ("fields", "words"),
    [
        ({"title": "  "}, "needs a title"),
        ({"title": "a\nb"}, "one line"),
        ({"name": "Big Name"}, "lower-case"),
        ({"name": "a--b"}, "lower-case"),
        ({"translation_of": "../x"}, "translation of"),
        ({"image": "https://x.example/a.png"}, "starts with /"),
        ({"image": "//x.example/a.png"}, "starts with /"),
        ({"lang": "de"}, "language"),
        ({"tags": ["a\nb"]}, "tags"),
        ({"body": "x" * 200_001}, "200,000"),
        ({"date": "2026-01-01"}, "no date"),
    ],
)
def test_a_field_no_article_can_have_is_refused(fields, words):
    with pytest.raises(BadArticle, match=words):
        clean({"title": "T", **fields})


# --- the file ------------------------------------------------------------------------
def test_an_exported_file_read_back_is_the_same_article():
    article = clean(FULL)
    found = file.read(file.write(article), file.file_name(article))
    assert found.not_kept == []
    assert clean(found.fields) == article


def test_a_half_written_article_survives_the_file_too():
    article = clean({"title": "T", "lang": "tr"})
    assert clean(file.read(file.write(article), "t.md").fields) == article


def test_the_header_is_what_the_site_reads():
    # Checked with a YAML reader by hand; the site refuses unknown fields.
    assert file.write(clean(FULL)).splitlines()[:11] == [
        "---",
        'title: "Say \\"hi\\": a #1 story"',
        "lang: en",
        "section: essays",
        "series: first-steps",
        "translationOf: merhaba-de",
        'description: "It\'s one line, with commas: and [brackets]."',
        'image: "/pictures/hi.webp"',
        "categories: [english, culture/web]",
        'tags: ["media literacy", "a, b", "true", "Müşteri", "it\'s"]',
        "---",
    ]


def test_a_file_of_the_site_is_read():
    text = (
        "\ufeff---\r\n# written by hand\r\ntitle: Plain words   # a comment\r\n"
        'date: 2026-12-24\r\ntime: "10:05"\r\nlang: tr\r\nreadersOnly: true\r\n'
        "description: 'It''s fine'\r\ncategories:\r\n  - english\r\n  - \"a b\"\r\n"
        "tags: []\r\n---\r\n\r\nBody\r\n"
    )
    found = file.read(text, "2026-12-24-plain-words.md")
    assert found.not_kept == ["date", "time", "readersOnly"]
    article = clean(found.fields)
    assert (article["title"], article["name"]) == ("Plain words", "plain-words")
    assert article["description"] == "It's fine"
    assert (article["categories"], article["tags"]) == (["english", "a b"], [])
    assert (article["lang"], article["body"]) == ("tr", "Body")


def test_a_file_without_a_header_starts_with_its_heading():
    found = file.read("# My *first* text #\n\nBody\n\n## More\n", "Some File.markdown")
    assert found.fields == {
        "title": "My *first* text",
        "name": "some-file",
        "body": "\nBody\n\n## More\n",
    }


@pytest.mark.parametrize(
    ("header", "words"),
    [
        ("title: T\nnonsense", "line 3 .*field: value"),
        ("title: |\n  long", "line 2 .*only text and lists"),
        ("title: {a: b}", "line 2"),
        ('title: "open', "line 2 .*quote"),
        ("tags: [a, b", "line 2 .*closed"),
        ("tags: [a, [b]]", "line 2"),
        ("title: a\ntitle: b", "line 3 .*twice"),
        ("title: [a]", "must be text"),
    ],
)
def test_a_header_that_cannot_be_read_says_where(header, words):
    with pytest.raises(BadArticle, match=words):
        file.read(f"---\n{header}\n---\nBody", "a.md")


# --- save, versions, archive ---------------------------------------------------------
def test_every_saved_text_is_kept(client):
    article = _new(client, body="one")
    assert (article["version"], article["name"]) == (1, "a-title")
    article = _save(client, article, body="two", tags=["t"]).json()
    assert (article["version"], article["body"]) == (2, "two")
    assert _save(client, article, body="two\n").json()["version"] == 2  # the same
    path = f"/api/articles/{article['id']}/versions"
    assert [v["version"] for v in client.get(path).json()["versions"]] == [2, 1]
    assert client.get(f"{path}/1").json()["body"] == "one"
    assert client.get(f"{path}/3").status_code == 404


def test_a_save_over_a_newer_version_is_refused(client):
    article = _new(client, body="one")
    assert _save(client, article, body="two").status_code == 200
    late = _save(client, article, body="three")
    assert late.status_code == 409
    assert "version 2 was saved since" in late.json()["detail"]
    assert client.get(f"/api/articles/{article['id']}").json()["body"] == "two"


def test_archive_restore_and_delete(client):
    article = _new(client)
    path = f"/api/articles/{article['id']}"
    assert client.delete(path).status_code == 409
    client.post(f"{path}/archive")
    assert _save(client, article, body="x").status_code == 409
    page = client.get("/api/articles").json()
    assert (page["articles"], page["archived"]) == ([], 1)
    assert client.get("/api/articles?archived=true").json()["articles"]
    client.post(f"{path}/restore")
    assert _save(client, article, body="x").status_code == 200
    client.post(f"{path}/archive")
    assert client.delete(path).status_code == 204
    assert client.get(path).status_code == 404
    left = get_pool().execute("SELECT COUNT(*) FROM article_versions").fetchone()[0]
    assert left == 0


def test_import_export_and_read_back(client):
    made = client.post(
        "/api/articles/import",
        json={
            "filename": "2026-01-02-hello.md",
            "text": "---\ntitle: Hi\ndate: x\n---\nA",
        },
    )
    assert made.status_code == 201
    article, not_kept = made.json()["article"], made.json()["not_kept"]
    assert (article["name"], not_kept) == ("hello", ["date"])

    export = client.get(f"/api/articles/{article['id']}/file")
    assert export.headers["content-disposition"] == 'attachment; filename="hello.md"'
    back = client.post(
        "/api/articles/import",
        json={
            "filename": "hello (1).md",
            "text": export.text.replace("\nA\n", "\nB\n"),
            "article_id": article["id"],
            "version": 1,
        },
    ).json()["article"]
    assert (back["version"], back["name"], back["body"]) == (2, "hello", "B")

    bad = client.post(
        "/api/articles/import", json={"filename": "a.md", "text": "---\n?\n---\n"}
    )
    assert bad.status_code == 422 and "line 2" in bad.json()["detail"]


# --- from a note ---------------------------------------------------------------------
def test_a_note_becomes_an_article_and_stays_as_it_is(client):
    note = add_note("Müşteri sordu: neden şimdi?\n\nİkinci paragraf")
    article = _new(client, source_note_id=note["id"])
    assert article["title"] == "Müşteri sordu: neden şimdi?"
    assert (article["body"], article["lang"]) == (note["text"], "tr")
    kept = client.get(f"/api/notes/{note['id']}").json()
    assert (kept["state"], kept["article_id"]) == ("used", article["id"])
    assert kept["article_title"] == article["title"]
    edit = client.patch(f"/api/notes/{note['id']}", json={"text": "x"})
    assert edit.status_code == 409 and "already the article" in edit.json()["detail"]
    again = client.post("/api/articles", json={"source_note_id": note["id"]})
    assert again.status_code == 409

    client.post(f"/api/articles/{article['id']}/archive")
    assert client.get(f"/api/notes/{note['id']}").json()["state"] == "open"
    client.post(f"/api/notes/{note['id']}/drop")
    assert client.delete(f"/api/notes/{note['id']}").status_code == 204
    assert client.get(f"/api/articles/{article['id']}").json()["source_note_id"] is None


# --- who may read --------------------------------------------------------------------
def _agent(name, **params):
    return actions.run(name, params, origin="agent")


def test_an_agent_sees_its_own_articles_and_the_opened_ones(client):
    private = _new(client, title="Private", body=SECRET)
    own = _agent("articles.create", title="Mine", body="x")["article"]
    assert own["agents_may_read"] and own["origin"] == "agent"
    assert [a["title"] for a in _agent("articles.list")["articles"]] == ["Mine"]
    for name, params in (
        ("articles.get", {}),
        ("articles.edit", {"version": 1, "body": "y"}),
    ):
        with pytest.raises(ActionError, match="no article") as refused:
            _agent(name, article_id=private["id"], **params)
        assert refused.value.code == "not_found"

    client.post(f"/api/articles/{private['id']}/agents", json={"allowed": True})
    edited = _agent("articles.edit", article_id=private["id"], version=1, body="y")
    assert (edited["article"]["version"], edited["article"]["title"]) == (2, "Private")
    with pytest.raises(ActionError) as late:
        _agent("articles.edit", article_id=private["id"], version=1, body="z")
    assert late.value.code == "conflict"

    client.post(f"/api/articles/{private['id']}/archive")
    with pytest.raises(ActionError, match="no article"):
        _agent("articles.get", article_id=private["id"])


def test_chat_has_no_article_action_and_an_agent_cannot_publish():
    names = [name for name in actions.ACTIONS if name.startswith("articles.")]
    assert sorted(names) == [
        "articles.approve",
        "articles.check",
        "articles.create",
        "articles.edit",
        "articles.get",
        "articles.list",
        "articles.publish",
        "articles.take_back",
    ]
    assert not {entry["name"] for entry in converse.catalog()} & set(names)
    for name in names:
        with pytest.raises(ActionError) as refused:
            actions.run(name, {}, origin="chat")
        assert refused.value.code == "refused"
    hints = {t.name: t.annotations.read_only_hint for t in server.tools()}
    assert hints["articles_get"] and hints["articles_list"] and hints["articles_check"]
    assert not hints["articles_edit"]


def test_no_event_log_or_model_gets_a_word(client, caplog, monkeypatch):
    monkeypatch.setattr(freellmapi, "enabled", lambda: pytest.fail("asked a model"))
    with caplog.at_level(logging.DEBUG):
        note = add_note(f"{SECRET} one")
        article = _new(client, source_note_id=note["id"])
        _save(client, article, title=f"{SECRET} two", tags=[SECRET])
        path = f"/api/articles/{article['id']}"
        client.get(f"{path}/file")
        client.post(f"{path}/agents", json={"allowed": True})
        _agent("articles.edit", article_id=article["id"], version=2, body=SECRET)
        client.post(f"{path}/archive")
        client.delete(path)
    assert SECRET not in caplog.text
    recorded = get_pool().execute("SELECT * FROM events").fetchall()
    assert recorded and SECRET not in json.dumps([list(row) for row in recorded])
    kinds = {kind for kind in events.KINDS if kind.startswith("article.")}
    assert "article.saved" in kinds


def test_an_agent_cannot_start_from_a_note():
    note = add_note(SECRET)
    with pytest.raises(ActionError, match="no parameter source_note_id"):
        _agent("articles.create", title="T", source_note_id=note["id"])
    assert write.listed() == []
