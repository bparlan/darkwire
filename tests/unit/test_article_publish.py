"""M43S3: an approved article goes live once, or not at all.

Every request goes to an in-memory GitHub. A lost answer or a dead process at
any write leads to one post, one pull request and one merge; what is not
approved, switched off or changed on the way never gets there.
"""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from autonomedia import actions, apis, today, worker
from autonomedia.actions import ActionError
from autonomedia.articles import approval, file, publish, write
from autonomedia.core import database
from autonomedia.core.config import registry
from autonomedia.core.database import get_pool, set_runtime_flag
from autonomedia.core.netutil import repository_name
from autonomedia.web.app import app
from tests.fake_github import KEY, REPOSITORY, Cut, FakeGitHub

SITE = "https://example.com"
READY = {
    "title": "A slow walk",
    "description": "What a slow walk through one old town taught me about looking.",
    "section": "essays",
    "categories": ["english"],
    "body": "I walked. See [this](/2026/05/01/old/).",
}


@pytest.fixture
def github(monkeypatch):
    monkeypatch.setenv("SITE_GITHUB_TOKEN", "site-token")
    registry.save(
        {"site_url": SITE, "site_repository": REPOSITORY, "publish_enabled": True}
    )
    fake = FakeGitHub()
    monkeypatch.setattr(
        apis,
        "http_client",
        lambda transport=None: httpx.AsyncClient(transport=fake.transport()),
    )
    return fake


def _approved(**fields) -> dict:
    article = write.create(READY | fields)
    return approval.approve(article["id"], article["version"])


def _site(fake: FakeGitHub):
    """The website, built from the main branch."""

    async def get(url: str) -> bytes:
        if (found := fake.page(SITE, url)) is not None:
            return found
        answer = httpx.Response(404, request=httpx.Request("GET", url))
        raise httpx.HTTPStatusError("404", request=answer.request, response=answer)

    return get


def _advance(fake: FakeGitHub, article: dict, get=None) -> str:
    return asyncio.run(publish.advance(article["id"], get=get or _site(fake)))


def _post(article: dict) -> dict:
    post = database.get_article_post(article["id"])
    assert post is not None
    return post


def _age(article: dict, minutes: int) -> None:
    pool = get_pool()
    pool.execute(
        "UPDATE article_posts SET step_at = datetime('now', ?) WHERE article_id = ?",
        (f"-{minutes} minutes", article["id"]),
    )
    pool.commit()


def _once(fake: FakeGitHub, article: dict) -> None:
    """Exactly this article is on the main branch, by one merged pull request."""
    post = _post(article)
    assert post["state"] == "published", post
    new = [name for name in fake.files("main") if name.endswith("-a-slow-walk.md")]
    assert new == [post["path"]]
    day = approval.today()
    assert fake.files("main")[post["path"]] == file.write(article, day).encode()
    assert [pull["merged"] for pull in fake.pulls] == [True]
    # Only a merged branch may be left over, and then it is said.
    if list(fake.branches) != ["main"]:
        assert "post/a-slow-walk may still be there" in post["note"]


# --- the way there -------------------------------------------------------------------
def test_an_approved_article_goes_live_with_proof(github):
    article = _approved()
    started = publish.start(article["id"], 1)
    assert started["state"] == "publishing" and github.requests == []
    assert _advance(github, article) == "published"
    _once(github, article)
    assert list(github.branches) == ["main"]
    post = _post(article)
    assert post["url"] == SITE + approval.site_address(article, approval.today())
    assert post["pull_url"] and post["merged_at"] and post["note"] is None
    (told,) = github.told
    assert told["urlList"] == [post["url"]] and told["key"] == KEY
    # One branch, one file, one pull request, one merge, the branch dropped.
    assert [line.split(" ")[0] for line in github.writes] == [
        *("POST", "PUT", "POST", "PUT", "DELETE")
    ]


@pytest.mark.parametrize("number", range(5))
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("how", [httpx.ReadTimeout("lost"), Cut()])
def test_cut_off_at_any_write_it_still_goes_live_once(github, number, when, how):
    article = _approved()
    publish.start(article["id"], 1)
    broken = []

    def fail(at: int, moment: str) -> None:
        if (at, moment) == (number, when) and not broken:
            broken.append(at)
            raise how

    github.fail = fail
    for _ in range(4):
        try:
            _advance(github, article)
        except Cut:
            assert _post(article)["state"] == "publishing"
    assert broken
    _once(github, article)


@pytest.mark.parametrize("number", range(4))
def test_stopped_after_a_cut_nothing_is_left(github, number):
    article = _approved()
    publish.start(article["id"], 1)

    def fail(at: int, moment: str) -> None:
        if (at, moment) == (number, "after"):
            github.fail = lambda at, moment: None
            raise Cut

    github.fail = fail
    with pytest.raises(Cut):
        _advance(github, article)
    if number == 3:  # merged, only not recorded
        with pytest.raises(publish.NotPublishable, match="it is merged"):
            asyncio.run(publish.stop(article["id"]))
        return
    assert asyncio.run(publish.stop(article["id"]))["state"] == "ended"
    assert list(github.branches) == ["main"]
    assert not [pull for pull in github.pulls if pull["state"] == "open"]
    assert not database.get_article(article["id"])["approved"]


def test_the_worker_goes_on_after_a_restart(github, monkeypatch):
    article = _approved()
    publish.start(article["id"], 1)
    github.conclusion = None
    assert asyncio.run(worker.run_one(publish.JOB_KIND))
    assert _post(article)["note"] == "waiting for your site's check"
    github.conclusion = "success"
    monkeypatch.setattr(publish.fetch, "http_getter", lambda *a, **k: _site(github))
    assert publish.plan() == {"queued": 1}
    assert asyncio.run(worker.run_one(publish.JOB_KIND))
    _once(github, article)
    assert publish.plan() == {"queued": 0}


# --- what never gets there -----------------------------------------------------------
def test_without_approval_no_request_is_made(github):
    article = write.create(READY)
    with pytest.raises(database.ArticleRefused, match="approve"):
        publish.start(article["id"], 1)
    approval.approve(article["id"], 1)
    write.save(article["id"], {"body": "Other"}, 1)
    with pytest.raises(database.ArticleRefused, match="approve"):
        publish.start(article["id"], 2)
    assert publish.plan() == {"queued": 0} and github.requests == []


def test_the_switches_stop_it_at_the_start_and_on_the_way(github):
    article = _approved()
    registry.save({"publish_enabled": False})
    with pytest.raises(publish.NotPublishable, match="switched off"):
        publish.start(article["id"], 1)
    registry.save({"publish_enabled": True})
    publish.start(article["id"], 1)
    set_runtime_flag("halt", "three failures")
    _age(article, 500)
    assert _advance(github, article) == "publishing"  # held, not timed out
    assert "three failures" in _post(article)["note"] and github.requests == []


def test_switched_off_while_waiting_nothing_is_merged(github):
    article = _approved()
    publish.start(article["id"], 1)
    github.conclusion = None
    _advance(github, article)
    github.conclusion = "success"
    registry.save({"publish_enabled": False})
    _advance(github, article)
    assert not github.pulls[0]["merged"]
    registry.save({"publish_enabled": True})
    _advance(github, article)
    _once(github, article)


@pytest.mark.parametrize("key", ["site_url", "site_repository", "SITE_GITHUB_TOKEN"])
def test_what_is_not_set_up_is_named(github, monkeypatch, key):
    article = _approved()
    if key.isupper():
        monkeypatch.delenv(key)
    else:
        registry.reset(key)
    with pytest.raises(publish.NotPublishable, match="Darkwire needs"):
        publish.start(article["id"], 1)


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", "neutral"])
def test_a_check_that_did_not_pass_merges_nothing(github, conclusion):
    article = _approved()
    publish.start(article["id"], 1)
    github.conclusion = conclusion
    assert _advance(github, article) == "ended"
    post = _post(article)
    assert "did not pass: https://github.com/run/1" in post["reason"]
    assert not github.pulls[0]["merged"] and github.pulls[0]["state"] == "closed"
    assert list(github.branches) == ["main"]
    # Corrected and approved again, it goes the whole way once more.
    assert not database.get_article(article["id"])["approved"]
    github.conclusion = "success"
    again = write.save(article["id"], {"body": "Better."}, 1)
    again = approval.approve(article["id"], again["version"])
    publish.start(article["id"], 2)
    assert _advance(github, again) == "published"


def test_a_name_the_site_has_is_never_written_over(github):
    github.push("main", "content/blog/2020-01-01-a-slow-walk.md", b"mine")
    article = _approved()
    publish.start(article["id"], 1)
    assert _advance(github, article) == "ended"
    assert "already has a post" in _post(article)["reason"] and github.writes == []


def test_a_strange_branch_is_left_alone(github):
    github.branches["post/a-slow-walk"] = github.branches["main"]
    github.bases["post/a-slow-walk"] = dict(github.files("main"))
    github.push("post/a-slow-walk", "content/site.yaml", b"other")
    article = _approved()
    publish.start(article["id"], 1)
    assert _advance(github, article) == "stuck"
    assert "something else" in _post(article)["reason"] and not github.pulls
    left = asyncio.run(publish.stop(article["id"]))
    assert "left alone" in left["reason"] and "post/a-slow-walk" in github.branches


def test_a_pull_request_somebody_changed_is_not_merged(github):
    article = _approved()
    publish.start(article["id"], 1)
    github.conclusion = None
    _advance(github, article)
    github.push("post/a-slow-walk", "content/site.yaml", b"other")
    github.conclusion = "success"
    assert _advance(github, article) == "stuck"
    assert not github.pulls[0]["merged"]


def test_closed_or_merged_on_github_is_noticed(github):
    article = _approved()
    publish.start(article["id"], 1)
    github.conclusion = None
    _advance(github, article)
    github.pulls[0]["state"] = "closed"
    assert _advance(github, article) == "ended"
    assert "closed on GitHub" in _post(article)["reason"]


def test_an_article_changed_behind_its_back_is_not_sent(github):
    article = _approved()
    publish.start(article["id"], 1)
    pool = get_pool()
    pool.execute("UPDATE article_versions SET body = 'Not approved'")
    pool.commit()
    assert _advance(github, article) == "stuck" and github.requests == []


# --- prove or park -------------------------------------------------------------------
def test_merged_but_not_live_waits_then_asks(github):
    article = _approved()
    publish.start(article["id"], 1)

    async def old(url: str) -> bytes:
        return b"<html>something</html>"

    assert _advance(github, article, get=old) == "publishing"
    assert "not with this text" in _post(article)["note"]
    _age(article, 16)
    assert _advance(github, article, get=old) == "stuck"
    assert database.count_stuck_articles() == 1
    (card,) = today.needs(today.Needs(stuck_articles=1))
    assert card["view"] == "articles"
    writes = list(github.writes)
    assert publish.look_again(article["id"])["state"] == "publishing"
    assert _advance(github, article) == "published"
    assert github.writes == writes  # it only looked
    with pytest.raises(publish.NotPublishable):
        publish.look_again(article["id"])


def test_a_refused_token_asks_at_once_and_an_outage_waits(github):
    article = _approved()
    publish.start(article["id"], 1)
    github.token_ok = False
    assert _advance(github, article) == "stuck"
    assert "GitHub refused the token (Bad credentials)" in _post(article)["reason"]
    github.token_ok = True
    publish.look_again(article["id"])

    def down(at: int, moment: str) -> None:
        raise httpx.ConnectError("no network")

    github.fail = down
    assert _advance(github, article) == "publishing"
    _age(article, 31)
    assert _advance(github, article) == "stuck"


def test_search_engines_are_a_note_only(github):
    del github.main[f"public/{KEY}.txt"]
    github.branches["main"] = github._commit(github.main | {"public/a.txt": b""})
    article = _approved()
    publish.start(article["id"], 1)
    assert _advance(github, article) == "published"
    assert "Search engines were not told" in _post(article)["note"]


# --- meanwhile and after -------------------------------------------------------------
def test_on_its_way_and_published_nothing_here_changes_it(github):
    article, other = _approved(), _approved(name="other")
    publish.start(article["id"], 1)
    with pytest.raises(database.ArticleRefused, match="another article"):
        publish.start(other["id"], 1)
    with TestClient(app) as client:
        path = f"/api/articles/{article['id']}"
        for _ in range(2):
            for method, act, body in (
                ("PUT", "", {"version": 1, "body": "x"}),
                ("POST", "/approve", {"version": 1}),
                ("POST", "/unapprove", None),
                ("POST", "/publish", {"version": 1}),
            ):
                assert client.request(method, path + act, json=body).status_code == 409
            if _post(article)["state"] == "publishing":
                assert client.post(f"{path}/archive").status_code == 409
            _advance(github, article)
        assert client.get("/api/articles").json()["articles"][1]["post"]["state"]
        assert client.post(f"{path}/stop").status_code == 409


def test_taking_back_opens_one_pull_request_and_merges_nothing(github):
    article = _approved()
    with pytest.raises(publish.NotPublishable):
        asyncio.run(publish.take_back(article["id"]))
    publish.start(article["id"], 1)
    _advance(github, article)
    for _ in range(2):
        post = asyncio.run(publish.take_back(article["id"]))
        assert post["removal_url"].endswith("/pull/2")
    assert len(github.pulls) == 2 and not github.pulls[1]["merged"]
    assert post["path"] in github.files("main")
    assert post["path"] not in github.files("remove/a-slow-walk")


def test_only_the_operator_publishes_and_takes_back(github):
    article = _approved()
    database.open_to_agents(article["id"], True)
    for origin in ("agent", "chat"):
        for name, more in (
            ("articles.publish", {"version": 1}),
            ("articles.take_back", {}),
        ):
            with pytest.raises(ActionError) as refused:
                given = {"article_id": article["id"], **more}
                actions.run(name, given, origin=origin)
            assert refused.value.code == "refused"
    given = {"article_id": article["id"], "version": 1}
    done = actions.run("articles.publish", given, origin="operator")
    assert done["post"]["state"] == "publishing"


def test_no_event_or_log_has_the_token_or_a_word(github, caplog):
    article = _approved(title="Zebra canary", body="zebra-canary text")
    with caplog.at_level(logging.DEBUG, logger="autonomedia"):
        publish.start(article["id"], 1)
        _advance(github, article)
    rows = [dict(row) for row in get_pool().execute("SELECT * FROM events")]
    found = json.dumps(rows, default=str) + caplog.text
    assert "article.published" in found
    assert "site-token" not in found and "canary text" not in found


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("someone/site", "someone/site"),
        ("https://github.com/someone/my.site.git/", "someone/my.site"),
        ("someone", None),
        ("someone/site/../../other", None),
        ("a/b?x=1", None),
        ("../x", None),
    ],
)
def test_a_repository_is_owner_and_name(raw, name):
    if name is None:
        with pytest.raises(ValueError, match="owner/name"):
            repository_name(raw)
    else:
        assert repository_name(raw) == name
