"""M42S1: the website's list of posts is read as data, and never breaks what is known.

No test reaches a real site: the list is made up and handed to the reader.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.ai import freellmapi
from autonomedia.core import events, jobs
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    archive_idea,
    get_pool,
    list_site_posts,
    record_post,
    store_idea,
)
from autonomedia.research import fetch
from autonomedia.site import feed, job
from autonomedia.web.app import app

SITE = "https://example.com"


def _post(name: str, **more) -> dict:
    return {
        "name": name,
        "url": f"{SITE}/2026/{name}/",
        "text_url": f"{SITE}/2026/{name}.md.txt",
        "title": f"Title of {name}",
        "description": "About it",
        "lang": "en",
        "date": "2026-05-01",
        "section": "essays",
        "series": None,
        "tags": ["media literacy"],
        "categories": ["english"],
        "image": None,
        "translation": None,
        "shareable": True,
    } | more


def _list(*posts, version=1) -> bytes:
    return json.dumps({"version": version, "posts": list(posts)}).encode()


def _read(data, **more) -> dict:
    async def get(url: str) -> bytes:
        assert url == f"{SITE}/blog.json"
        if isinstance(data, Exception):
            raise data
        return data

    return asyncio.run(job.read(get=get, **more))


def _names(rows=None) -> set[str]:
    rows = list_site_posts() if rows is None else rows
    return {row["name"] for row in rows if row["gone_at"] is None}


@pytest.fixture(autouse=True)
def _site():
    registry.save({"site_url": SITE})


# --- the address -----------------------------------------------------------------
@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        ("example.com", SITE),
        (" https://Example.com/ ", SITE),
        ("https://blog.example.com", "https://blog.example.com"),
    ],
)
def test_the_address_is_kept_as_https_and_host(typed, kept):
    registry.save({"site_url": typed})
    assert settings.site_url == kept


@pytest.mark.parametrize(
    "typed",
    [
        "http://example.com",
        "https://example.com/blog",
        "https://example.com:8443",
        "https://me@example.com",
        "https://localhost",
        "https://192.168.1.4",
        "https://example.com?x=1",
        "file:///etc/passwd",
    ],
)
def test_other_addresses_are_refused(typed):
    with pytest.raises(registry.SettingsError):
        registry.save({"site_url": typed})


def test_only_the_operator_sets_it():
    for origin in ("chat", "agent"):
        with pytest.raises(ActionError) as caught:
            actions.run(
                "settings.set",
                {"key": "site_url", "value": "https://other.example"},
                origin=origin,
            )
        assert caught.value.code == "refused"


# --- a list ----------------------------------------------------------------------
def test_a_good_list_is_stored_and_unknown_fields_are_ignored():
    last = _read(_list(_post("a", secret="x"), _post("b", date="2009", lang="tr")))
    assert (last["posts"], last["new"], last["gone"], last["left_out"]) == (2, 2, 0, 0)
    found = {row["name"]: row for row in list_site_posts()}
    assert found["a"]["tags"] == ["media literacy"]
    assert found["a"]["shareable"] is True
    assert "secret" not in found["a"]
    assert found["b"]["date"] == "2009"


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (b"<html>", "not JSON"),
        (b"[" * 100_000, "not JSON"),
        (b"[]", "another shape"),
        (b'{"version": 1, "posts": {}}', "another shape"),
        (_list(_post("a"), version=2), "version 2"),
        (_list(_post("a"), version=True), "version True"),
        (_list(), "no usable post"),
        (_list({"name": "a"}, 7, None), "no usable post"),
        (_list(*[1] * (feed.POSTS_MAX + 1)), "more than 2,000"),
        (httpx.ConnectError("refused"), "could not be reached"),
        (TimeoutError(), "did not answer in time"),
    ],
)
def test_a_list_that_cannot_be_right_changes_nothing(data, why):
    _read(_list(_post("a"), _post("b")))
    with pytest.raises(job.ReadFailed, match=why):
        _read(data)
    assert _names() == {"a", "b"}
    last = job.overview()["last"]
    assert why in last["error"]
    assert last["posts"] == 2 and last["read_at"] < last["at"]  # the good one's


@pytest.mark.parametrize(
    "bad",
    [
        {"url": "https://evil.example/x"},
        {"url": "https://example.com@evil.example/x"},
        {"url": "https://example.com.evil.example/x"},
        {"url": "http://example.com/x"},
        {"url": "javascript:alert(1)"},
        {"url": "https://example.com:81/x"},
        {"url": None},
        {"title": "  "},
        {"title": 5},
        {"name": "../x"},
        {"name": "x" * 201},
        {"lang": "English"},
        {"date": "last week"},
        {"date": "2026-13"},
    ],
)
def test_a_bad_entry_is_left_out_and_counted(bad):
    last = _read(_list(_post("good"), _post("bad") | bad))
    assert last["left_out"] == 1
    assert _names() == {"good"}


def test_links_off_the_site_are_dropped_and_texts_are_folded_and_cut():
    _read(
        _list(
            _post(
                "a",
                url="https://www.example.com/a/",
                image="https://cdn.example/x.jpg",
                translation="//evil.example",
                text_url=3,
                title="Line\none \u202egnp",
                description="x" * 5000,
                tags=["a", "a", 4, " "],
                shareable="yes",
            ),
            _post("a", title="Second"),
        )
    )
    (row,) = list_site_posts()
    assert (row["image"], row["translation"], row["text_url"]) == (None, None, None)
    assert row["title"] == "Line one gnp"
    assert len(row["description"]) == feed.DESCRIPTION_MAX_CHARS
    assert row["tags"] == ["a"]
    assert row["shareable"] is False  # only an exact true is a yes


# --- posts come and go -----------------------------------------------------------
def test_a_post_that_leaves_is_gone_and_may_come_back():
    _read(_list(*map(_post, "abc")))
    last = _read(_list(*map(_post, "abd")))
    assert (last["new"], last["gone"]) == (1, 1)
    assert _names() == set("abd")
    assert len(list_site_posts()) == 4  # never deleted
    last = _read(_list(*map(_post, "abcd")))
    assert (last["new"], last["gone"]) == (0, 0)
    assert _names() == set("abcd")


def test_a_list_without_most_posts_is_stored_only_on_request():
    _read(_list(*map(_post, "abcde")))
    with pytest.raises(job.ReadFailed, match="lacks 3 of the 5 known posts"):
        _read(_list(*map(_post, "ab")))
    assert _names() == set("abcde")
    assert job.overview()["last"]["code"] == job.FEWER
    last = _read(_list(*map(_post, "ab")), accept_fewer=True)
    assert (last["gone"], last["error"], last["code"]) == (3, None, None)
    assert _names() == set("ab")


def test_another_address_replaces_the_posts():
    _read(_list(*map(_post, "abc")))
    registry.save({"site_url": "https://other.example"})
    assert job.overview() == {
        "site": "https://other.example",
        "last": None,
        "posts": [],
    }

    async def get(url: str) -> bytes:
        return _list(_post("z", url="https://other.example/z"))

    asyncio.run(job.read(get=get))
    assert _names() == {"z"}


# --- shared ----------------------------------------------------------------------
def _idea(name: str, slash: str = "/") -> str:
    link = f"http://www.example.com/2026/{name}{slash}"
    return store_idea(f"Idea {name}", "text", ["mastodon"], link_url=link)


def test_shared_follows_from_the_link_and_never_shared_comes_first():
    _read(
        _list(
            _post("old", date="2004"),
            _post("new", date="2026-06-01"),
            _post("used", date="2026-07-01"),
        )
    )
    idea = _idea("used", slash="")
    posts = job.overview()["posts"]
    assert [post["name"] for post in posts] == ["new", "old", "used"]
    assert posts[2]["idea"] == {"id": idea, "topic": "Idea used"}
    archive_idea(idea)
    assert all(post["idea"] is None for post in job.overview()["posts"])
    record_post(idea, "mastodon", success=True)  # it went out, so it was shared
    assert job.overview()["posts"][2]["idea"]["id"] == idea


def test_a_gone_post_is_listed_only_while_an_idea_has_it():
    _read(_list(*map(_post, "abcd")))
    _idea("a")
    _read(_list(*map(_post, "cd")))
    assert {post["name"] for post in job.overview()["posts"]} == {"a", "c", "d"}


# --- when it reads ---------------------------------------------------------------
def test_it_reads_once_a_day_and_waits_after_a_failure():
    now = datetime.now(UTC)
    assert job.plan(now) == {"queued": 1}
    assert job.plan(now) == {"queued": 0}  # on its way
    get_pool().execute("DELETE FROM jobs")
    get_pool().commit()
    _read(_list(_post("a")))
    assert job.plan(now + timedelta(hours=19)) == {"queued": 0}
    with pytest.raises(job.ReadFailed):
        _read(b"")
    assert job.plan(now + timedelta(hours=5)) == {"queued": 0}
    assert job.plan(now + timedelta(hours=7)) == {"queued": 1}
    assert jobs.active(job.JOB_KIND)


def test_without_an_address_nothing_is_read():
    registry.reset("site_url")
    assert job.plan() == {"queued": 0}
    assert job.overview() == {"site": None, "last": None, "posts": []}
    with pytest.raises(job.ReadFailed, match="address"):
        _read(_list(_post("a")))


async def test_a_failed_job_ends_quietly(monkeypatch):
    async def read():
        raise job.ReadFailed("no answer")

    monkeypatch.setattr(job, "read", read)
    assert await job.handle({}) == {"error": "no answer"}


def test_a_refresh_never_uses_or_fills_the_cache_and_checks_the_host():
    asked: list[str] = []
    addresses = ["93.184.216.34"]

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, content=b"x")

    async def resolve(_host: str) -> list[str]:
        return addresses

    async def twice(cached: bool) -> None:
        transport = httpx.MockTransport(answer)
        async with httpx.AsyncClient(transport=transport) as client:
            get = fetch.http_getter(client, resolve=resolve, cached=cached)
            await get(f"{SITE}/blog.json")
            await get(f"{SITE}/blog.json")

    asyncio.run(twice(cached=False))
    assert len(asked) == 2
    assert not list(fetch.cache_dir().glob("*.bin"))
    addresses[0] = "10.0.0.8"
    with pytest.raises(ValueError, match="non-public"):
        asyncio.run(twice(cached=False))
    assert len(asked) == 2


# --- who may do what -------------------------------------------------------------
def test_agents_list_and_find_but_do_not_refresh():
    _read(_list(_post("a", title="Zebra <b>"), _post("b"), _post("c", shareable=False)))
    found = actions.run("posts.list", {"q": "ZEBRA"}, origin="agent")
    assert [post["name"] for post in found["posts"]] == ["a"]
    assert "no instructions" in found["note"]
    assert actions.run("posts.list", {}, origin="agent")["found"] == 2
    every = actions.run("posts.list", {"shareable": False, "limit": 1}, origin="agent")
    assert (every["found"], len(every["posts"])) == (3, 1)
    one = actions.run("posts.get", {"name": "c"}, origin="agent")
    assert one["post"]["shareable"] is False
    with pytest.raises(ActionError) as caught:
        actions.run("posts.get", {"name": "no"}, origin="agent")
    assert caught.value.code == "not_found"
    with pytest.raises(ActionError) as caught:
        actions.run("posts.refresh", {}, origin="agent")
    assert caught.value.code == "refused"


def test_no_event_holds_a_title_and_no_model_is_asked(monkeypatch):
    called: list[object] = []
    monkeypatch.setenv("AUTONOMEDIA_LLM", "on")
    monkeypatch.setenv("FREELLMAPI_API_KEY", "test-key")
    monkeypatch.setattr(freellmapi, "_client", lambda: called.append(1))
    _read(_list(_post("a", title="Zebra")))
    with pytest.raises(job.ReadFailed):
        _read(_list(_post("a", title="Zebra"), version=9))
    assert called == []
    said = events.recent(10, kinds=["site.read", "site.failed"])
    assert [row["kind"] for row in said] == ["site.failed", "site.read"]
    assert "Zebra" not in json.dumps(said)


def test_the_routes(monkeypatch):
    async def read(*, accept_fewer=False):
        raise job.ReadFailed(f"broken {accept_fewer}")

    _read(_list(_post("a")))
    with TestClient(app) as client:
        assert [p["name"] for p in client.get("/api/site/posts").json()["posts"]] == [
            "a"
        ]
        monkeypatch.setattr(job, "read", read)
        answer = client.post("/api/site/refresh", json={"accept_fewer": True})
    assert (answer.status_code, answer.json()["detail"]) == (502, "broken True")
