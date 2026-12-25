"""M43S2: an article is checked, approved and rehearsed; nothing leaves the machine.

* What the website would refuse or break stops the approval; the rest is shown.
* An approval is for one version, and for the exact file it makes.
* What an agent added to the operator's words is named.
"""

from __future__ import annotations

import json
import socket

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.articles import approval, checks, file
from autonomedia.articles.fields import EMPTY, clean
from autonomedia.core import database
from autonomedia.core.config import registry, settings
from autonomedia.core.database import add_note, get_pool, sync_site_posts
from autonomedia.site import feed
from autonomedia.web.app import app

SITE = "https://example.com"
ABOUT = "What a slow walk through one old town taught me about looking at things."
READY = {
    "title": "A slow walk",
    "description": ABOUT,
    "section": "essays",
    "categories": ["english"],
    "body": "I walked.",
}


def _post(name: str, **more) -> dict:
    return {
        "name": name,
        "url": f"{SITE}/2026/05/01/{name}/",
        "text_url": None,
        "title": name,
        "description": "",
        "lang": "en",
        "date": "2026-05-01",
        "section": "essays",
        "series": "walks",
        "tags": [],
        "categories": ["english"],
        "image": None,
        "translation": None,
        "shareable": True,
    } | more


@pytest.fixture
def client():
    registry.save({"site_url": SITE})
    sync_site_posts([_post("old"), _post("gone"), _post("more")], "example.com")
    sync_site_posts([_post("old"), _post("more")], "example.com")
    with TestClient(app) as made:
        yield made


def _new(client, **fields) -> dict:
    answer = client.post("/api/articles", json=READY | fields)
    assert answer.status_code == 201, answer.text
    return answer.json()


def _post_to(client, article, act, **body):
    return client.post(f"/api/articles/{article['id']}/{act}", json=body)


def _approve(client, article):
    return _post_to(client, article, "approve", version=article["version"])


def _found(posts=None, **fields) -> list[checks.Problem]:
    rows = [
        {**post, "gone_at": None}
        for post in (posts if posts is not None else [_post("old")])
    ]
    return checks.problems(clean(READY | fields), site=checks.site_facts(rows, SITE))


# --- the checks ----------------------------------------------------------------------
def test_a_complete_article_has_no_problem():
    assert _found() == []


def test_everything_the_site_requires_is_asked_for():
    found = checks.problems(clean({"title": "日本"}, EMPTY), site=None)
    needed = {problem.field for problem in found if problem.must}
    assert needed == {"body", "name", "description", "section", "categories"}


@pytest.mark.parametrize(
    ("fields", "field", "must", "words"),
    [
        ({"name": "old"}, "name", True, "already has a post called old"),
        ({"section": "esays"}, "section", True, "It has: essays"),
        ({"series": "runs"}, "series", False, "runs"),
        ({"categories": ["english", "x"]}, "categories", False, "category x;"),
        ({"translation_of": "eski"}, "translation_of", False, "eski"),
        ({"description": "Short."}, "description", False, "6 characters"),
        ({"image": "/pictures/a.webp"}, "image", False, "/pictures/a.webp"),
        ({"body": "[a](page.html)"}, "body", True, "page.html"),
        ({"body": "[a](javascript:x)"}, "body", True, "javascript:x"),
        ({"body": "[a]()"}, "body", True, "(empty)"),
        ({"body": "[a][1]\n\n[1]: page"}, "body", True, "page"),
        ({"body": "[![Cat](/c.png)](page)"}, "body", True, "page"),
        ({"body": "[a](/2026/05/02/nope/)"}, "body", False, "/2026/05/02/nope/"),
        ({"body": f"[a]({SITE}/nope)"}, "body", False, f"{SITE}/nope"),
        ({"body": "![](/c.png)"}, "body", True, "/c.png"),
        ({"body": "![Cat](c.png)"}, "body", True, "c.png"),
        ({"body": "![Cat](/c.png)"}, "image", False, "/c.png"),
        ({"body": "One<br/>two <b class='x'>"}, "body", False, "<br/>, <b class='x'>"),
    ],
)
def test_a_problem_is_named(fields, field, must, words):
    found = [p for p in _found(**fields) if p.field == field and p.must == must]
    assert any(words in problem.text for problem in found), _found(**fields)


@pytest.mark.parametrize(
    "body",
    [
        "[a](https://other.example/x_(y)) [b](mailto:a@example.org) [c](#part)",
        f"[a](/2026/05/01/old) [b]({SITE}/2026/05/01/old/#end) [home](/)",
        "![Cat](https://other.example/c.png) <https://other.example/x>",
        "`[a](page)` and ``<b>`` and 1 < 2 > 0",
        "```\n[a](page) ![](x) <b>\n```\n",
        "~~~\n[a](page)\n",
    ],
)
def test_good_links_and_code_are_no_problem(body):
    assert _found(body=body) == []


def test_a_translation_is_the_only_one_and_in_another_language():
    turkish = [
        _post("eski", lang="tr"),
        _post("cevrilmis", lang="tr", translation=f"{SITE}/2026/05/02/done/"),
    ]
    assert _found(turkish, translation_of="eski") == []
    for fields, words in [
        ({"translation_of": "eski", "lang": "tr"}, "same language"),
        ({"translation_of": "cevrilmis"}, "already has a translation"),
    ]:
        (problem,) = _found(turkish, **fields)
        assert problem.must and words in problem.text


def test_without_the_sites_list_that_is_said_and_stops_nothing():
    found = _found(posts=[], section="anything")
    assert [(p.field, p.must) for p in found] == [("name", False)]
    # Posts of another site tell nothing about this one.
    other = [_post("a-slow-walk", url="https://other.example/a/")]
    assert [p.must for p in _found(posts=other)] == [False]


def test_a_list_without_categories_says_they_are_not_compared():
    found = _found(posts=[_post("old", categories=[])])
    assert [(p.field, p.must) for p in found] == [("categories", False)]


def test_a_long_hostile_text_is_checked_quickly():
    for piece in ("[", "![", "[a](", "`", "<a ", "```\n", "[a]("):
        _found(body=piece * (150_000 // len(piece)))


def test_the_sites_list_may_name_categories():
    entry = {**_post("a"), "categories": ["english", " x ", 3, "english"]}
    data = {"version": 1, "posts": [entry, {**_post("b"), "categories": None}]}
    first, second = feed.parse(json.dumps(data).encode(), SITE).posts
    assert (first["categories"], second["categories"]) == (["english", "x"], [])


# --- the approval --------------------------------------------------------------------
def test_a_missing_field_stops_the_approval(client):
    article = _new(client, description="")
    report = client.get(f"/api/articles/{article['id']}/check").json()
    assert not report["ready"] and report["problems"][0]["must"]
    answer = _approve(client, article)
    assert answer.status_code == 409 and "description" in answer.json()["detail"]
    assert not database.get_article(article["id"])["approved"]


def test_a_name_that_left_the_sites_list_is_still_taken(client):
    assert _approve(client, _new(client, name="gone")).status_code == 409


def test_two_articles_with_one_name_are_not_approved(client):
    _new(client)
    answer = _approve(client, _new(client))
    assert "Another article" in answer.json()["detail"]


def test_an_edit_ends_the_approval_and_the_same_text_does_not(client):
    article = _approve(client, _new(client)).json()
    assert article["approved"] and article["approved_version"] == 1
    path = f"/api/articles/{article['id']}"
    same = client.put(path, json={"version": 1, "body": READY["body"]}).json()
    assert same["approved"]
    changed = client.put(path, json={"version": 1, "body": "Other"}).json()
    assert not changed["approved"] and changed["approved_version"] == 1
    # The old words again are a new version: it is read and approved again.
    back = client.put(path, json={"version": 2, "body": READY["body"]}).json()
    assert not back["approved"]
    assert _post_to(client, article, "rehearse").status_code == 409


def test_only_the_newest_version_can_be_approved(client):
    article = _new(client)
    client.put(f"/api/articles/{article['id']}", json={"version": 1, "body": "New"})
    answer = _approve(client, article)
    assert answer.status_code == 409 and "version 2" in answer.json()["detail"]


def test_the_approval_is_taken_back_and_archiving_ends_it(client):
    article = _new(client)
    _approve(client, article)
    assert not _post_to(client, article, "unapprove").json()["approved"]
    _approve(client, article)
    _post_to(client, article, "archive")
    assert _approve(client, article).status_code == 409
    assert not _post_to(client, article, "restore").json()["approved"]


def test_only_the_operator_approves(client):
    article = _new(client)
    _post_to(client, article, "agents", allowed=True)
    given = {"article_id": article["id"], "version": 1}
    for origin in ("agent", "chat"):
        with pytest.raises(ActionError) as refused:
            actions.run("articles.approve", given, origin=origin)
        assert refused.value.code == "refused"
    done = actions.run("articles.approve", given, origin="operator")
    assert done["article"]["approved"]


def test_an_agents_edit_ends_the_approval(client):
    article = _new(client)
    _post_to(client, article, "agents", allowed=True)
    _approve(client, article)
    given = {"article_id": article["id"], "version": 1, "body": "I ran."}
    actions.run("articles.edit", given, origin="agent")
    assert not database.get_article(article["id"])["approved"]


def test_an_agent_checks_only_what_it_may_read(client):
    private = _new(client, name="secret-plan")
    with pytest.raises(ActionError) as refused:
        actions.run("articles.check", {"article_id": private["id"]}, origin="agent")
    assert refused.value.code == "not_found"
    fields = READY | {"name": "secret-plan"}
    own = actions.run("articles.create", fields, origin="agent")["article"]
    seen = actions.run("articles.check", {"article_id": own["id"]}, origin="agent")
    assert "Another article" not in json.dumps(seen)


# --- what an agent added -------------------------------------------------------------
def _added(client, article) -> list[str]:
    report = client.get(f"/api/articles/{article['id']}/check").json()
    return [p["text"] for p in report["problems"] if "agent" in p["text"].lower()]


def test_what_an_agent_added_is_named(client):
    note = add_note("I walked 12 km through the old town.")
    article = client.post("/api/articles", json={"source_note_id": note["id"]}).json()
    assert _added(client, article) == []
    _post_to(client, article, "agents", allowed=True)
    body = (
        "I walked twelve km. 80% of people never do, says https://claims.example/a. "
        "See [this](/2026/05/01/old/)."
    )
    given = {"article_id": article["id"], "version": 1, "body": body}
    actions.run("articles.edit", given, origin="agent")
    assert _added(client, article) == [
        "An agent added what you did not say: 80, https://claims.example/a."
    ]


def test_an_article_only_an_agent_wrote_is_said_to_be_one(client):
    own = actions.run("articles.create", READY, origin="agent")["article"]
    assert ["no text of yours" in text for text in _added(client, own)] == [True]


# --- the rehearsal -------------------------------------------------------------------
def test_a_rehearsal_writes_the_file_here_and_nowhere_else(client, monkeypatch):
    article = _new(client)
    assert _post_to(client, article, "rehearse").status_code == 409
    _approve(client, article)
    monkeypatch.setattr(
        socket, "create_connection", lambda *a, **k: pytest.fail("used the network")
    )
    made = _post_to(client, article, "rehearse").json()
    _post_to(client, article, "rehearse")
    folder = settings.db_path.parent / "rehearsals" / article["id"]
    (written,) = [path for path in folder.rglob("*") if path.is_file()]
    assert str(written) == made["file"] and made["file"].endswith(made["path"])
    assert written.read_text(encoding="utf-8") == made["text"]

    day = made["path"].removeprefix("content/blog/")[:10]
    assert made["path"] == f"content/blog/{day}-a-slow-walk.md"
    assert made["address"] == f"/{day.replace('-', '/')}/a-slow-walk/"
    assert made["text"].splitlines()[:3] == [
        "---",
        'title: "A slow walk"',
        f'date: "{day}"',
    ]
    # Beside the date it is the approved file.
    found = file.read(made["text"], written.name)
    assert found.not_kept == ["date"]
    assert clean(found.fields) == clean(READY)

    _post_to(client, article, "archive")
    client.delete(f"/api/articles/{article['id']}")
    assert not folder.exists()


def test_a_file_that_is_not_the_approved_one_is_refused(client):
    article = _new(client)
    _approve(client, article)
    pool = get_pool()
    pool.execute("UPDATE article_versions SET body = 'Changed behind its back'")
    pool.commit()
    with pytest.raises(database.ArticleRefused, match="approve the article again"):
        approval.rehearse(article["id"])


def test_events_hold_ids_only(client):
    article = _new(client, title="zebra-canary walk")
    _approve(client, article)
    _post_to(client, article, "rehearse")
    _post_to(client, article, "unapprove")
    rows = [dict(row) for row in get_pool().execute("SELECT * FROM events")]
    kinds = {row["kind"] for row in rows}
    assert {"article.approved", "article.rehearsed", "article.unapproved"} <= kinds
    assert "zebra" not in json.dumps(rows, default=str)
