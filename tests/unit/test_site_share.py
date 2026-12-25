"""M42S2: a post of the website becomes ideas, in its writer's own words.

No test reaches a real site: posts are stored directly, texts handed to the reader.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from autonomedia import actions, reserve
from autonomedia.actions import ActionError
from autonomedia.content import drafts
from autonomedia.core import events, jobs
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    archive_idea,
    get_idea,
    get_ideas_by_status,
    join_campaign,
    list_contents,
    save_content,
    store_idea,
    sync_site_posts,
)
from autonomedia.scheduler.view import GONE_REASON, schedule_view
from autonomedia.site import job, text
from autonomedia.site import share as sharing
from autonomedia.web.app import app

SITE = "https://example.com"
QUOTE = "Somebody else said this at great length and it is not the writer's to share."
FIRST = (
    "How much we trust our own **perception**, and how [mistaken](https://a.example/b"
    ' "t") that confidence really is. Do we know it? Three of us did.'
)
PLAIN = (
    "How much we trust our own perception, and how mistaken that confidence really is. "
    "Do we know it? Three of us did."
)
BODY = f"""# The title

Source: {SITE}/a/
Author: Somebody
Language: en

{FIRST}

## A heading that is long enough to be taken for a passage of the text, but is none

> {QUOTE}

```python
print("code is not prose, however long the line may be, and is left out as well")
```

- a list item that is long enough to be a passage but is only a part of a list of things

![An image with a long description that is long enough](https://a.example/x.jpg)

https://video.example/123456789012345678901234567890123456789012345678901234567890

Short one.
"""


def _post(name: str, **more) -> dict:
    return {
        "name": name,
        "url": f"{SITE}/{name}/",
        "text_url": f"{SITE}/{name}.md.txt",
        "title": f"Title of {name}",
        "description": "Why do we trust it? An essay from 2016.",
        "lang": "en",
        "date": "2026-05-01",
        "section": "essays",
        "series": None,
        "tags": ["media literacy", "time", "web 2", "more"],
        "categories": [],
        "image": None,
        "translation": None,
        "shareable": True,
    } | more


@pytest.fixture(autouse=True)
def _site():
    registry.save({"site_url": SITE, "publishable_platforms": ["mastodon", "x"]})
    sync_site_posts(
        [_post("a"), _post("b"), _post("c", shareable=False)], "example.com"
    )


async def _get(url: str) -> bytes:
    assert url == f"{SITE}/a.md.txt"
    return BODY.encode()


def _share(name: str = "a", **more) -> dict:
    return asyncio.run(sharing.share(name, get=_get, **more))


# --- the text --------------------------------------------------------------------
def test_only_the_writers_prose_is_offered():
    prose = text.read(BODY, "Why do we trust it? An essay.")
    assert prose.passages == [PLAIN]
    assert prose.questions == ["Why do we trust it?", "Do we know it?"]


@pytest.mark.parametrize(
    ("markdown", "plain"),
    [
        ("a *b* and __c__ and `d` and ~~e~~", "a b and c and d and e"),
        ("***both*** snake_case_name 2 * 3 * 4", "both snake_case_name 2 * 3 * 4"),
        (r"a \* b &amp; c<br>d", "a * b & cd"),
        ("note[^1] [x](https://e.example/a_(b)) end", "note x end"),
        ("over\ntwo  lines", "over two lines"),
    ],
)
def test_markdown_becomes_plain_words(markdown, plain):
    assert text.read(markdown).whole == plain


def test_a_very_long_paragraph_is_cut_between_sentences():
    sentence = "This sentence has some words in it and then it ends. "
    parts = text.read(sentence * 70).passages
    assert len(parts) == 3
    assert all(len(part) <= text.PASSAGE_MAX_CHARS for part in parts)
    assert " ".join(parts) == (sentence * 70).strip()
    assert text.read("x" * 2000).passages == []


def test_a_passage_must_stand_in_the_post():
    prose = text.read(BODY)
    assert text.holds(prose, "trust our own\n perception")
    for other in ("", " ", "trust our perception", QUOTE):
        assert not text.holds(prose, other)


# --- what is offered -------------------------------------------------------------
def test_the_dialog_gets_passages_questions_tags_and_own_works_platforms():
    found = asyncio.run(sharing.prepare("a", get=_get))
    assert found["passages"] == [PLAIN]
    assert found["hashtags"] == ["#MediaLiteracy", "#time", "#Web2"]
    assert found["platforms"] and set(found["platforms"]) >= {"mastodon", "x"}
    assert (found["problem"], found["shared"]) == (None, [])


def test_without_the_text_the_description_is_left():
    async def broken(_url):
        raise httpx.ConnectError("no")

    found = asyncio.run(sharing.prepare("a", get=broken))
    assert "could not be read" in found["problem"]
    assert (found["passages"], found["questions"]) == ([], ["Why do we trust it?"])
    made = asyncio.run(sharing.share("a", get=broken))
    assert len(made["ideas"]) == 1
    with pytest.raises(job.ReadFailed):
        asyncio.run(sharing.share("a", passage="any", description=False, get=broken))


def test_turkish_tags_keep_their_letters():
    assert sharing.hashtags(["insan hakları", "yapay zekâ", "42"], "tr") == [
        "#İnsanHakları",
        "#YapayZekâ",
    ]


# --- sharing ---------------------------------------------------------------------
def test_three_angles_are_three_ideas_of_one_campaign_with_queued_drafts():
    made = _share(passage="Three of us did.", question="Do we  know it?")
    ideas = [get_idea(row["id"]) for row in made["ideas"]]
    assert [idea["base_content"] for idea in ideas] == [
        "Why do we trust it? An essay from 2016.",
        "Three of us did.",
        "Do we know it?",
    ]
    for idea in ideas:
        assert idea["link_url"] == f"{SITE}/a/"
        assert (idea["topic"], idea["kind"]) == ("Title of a", "one_shot")
        assert idea["post_language"] == "en"
        assert idea["campaign_id"] == made["campaign_id"]
    assert {row["key"] for row in jobs.active("write")} == {i["id"] for i in ideas}
    assert events.recent(1, kinds=["site.shared"])[0]["data"] == {
        "ideas": [idea["id"] for idea in ideas]
    }
    assert job.overview()["posts"][-1]["name"] == "a"  # shared ones come last


def test_sharing_again_adds_to_one_campaign():
    first = _share()
    assert first["campaign_id"] is None
    second = _share(description=False, question="Do we know it?")
    third = _share(description=False, passage=PLAIN)
    ids = [made["ideas"][0]["id"] for made in (first, second, third)]
    assert second["campaign_id"] == third["campaign_id"]
    assert {get_idea(key)["campaign_id"] for key in ids} == {second["campaign_id"]}
    shared = asyncio.run(sharing.prepare("a", get=_get))["shared"]
    assert {row["id"] for row in shared} == set(ids)


def test_two_campaigns_are_never_merged():
    link = f"{SITE}/a/"
    pairs = [
        [store_idea(f"T{n}", f"{n} {m}", ["x"], link_url=link) for m in "ab"]
        for n in range(2)
    ]
    homes = [join_campaign(pair)["id"] for pair in pairs]
    made = _share()
    assert made["campaign_id"] in homes
    assert {get_idea(pair[0])["campaign_id"] for pair in pairs} == set(homes)


@pytest.mark.parametrize(
    ("name", "asked", "why"),
    [
        ("c", {}, "not for sharing"),
        ("a", {"description": False}, "at least one text"),
        ("a", {"passage": "These words are invented."}, "word for word"),
        ("a", {"passage": QUOTE}, "word for word"),
        ("a", {"question": "No question"}, "question mark"),
        ("a", {"question": "x" * 300 + "?"}, "300"),
        ("a", {"platforms": ["myspace"]}, "unknown platform"),
    ],
)
def test_what_does_not_do_is_refused_and_stores_nothing(name, asked, why):
    with pytest.raises(sharing.ShareRefused, match=why):
        _share(name, **asked)
    assert get_ideas_by_status(limit=None) == []


def test_the_same_text_is_not_shared_twice_but_again_after_undo():
    first = _share()["ideas"][0]["id"]
    with pytest.raises(sharing.ShareRefused, match="already"):
        _share(question="Do we know it?")
    assert len(get_ideas_by_status(limit=None)) == 1
    archive_idea(first)  # what Undo does
    assert _share()["ideas"]


def test_half_a_share_is_none(monkeypatch):
    def broken(*_args):
        raise RuntimeError("no")

    monkeypatch.setattr(sharing, "join_campaign", broken)
    with pytest.raises(RuntimeError):
        _share(question="Do we know it?")
    assert get_ideas_by_status(limit=None) == []
    assert jobs.active("write") == []


def test_a_gone_or_unknown_post_is_refused():
    sync_site_posts([_post("b"), _post("c", shareable=False)], "example.com")
    with pytest.raises(sharing.UnknownPost):
        _share()
    with pytest.raises(sharing.UnknownPost):
        _share("no")


# --- drafts ----------------------------------------------------------------------
def test_with_ai_off_the_draft_is_the_text_with_link_and_tags():
    idea = get_idea(_share(platforms=["mastodon"])["ideas"][0]["id"])
    row = asyncio.run(drafts.ensure_draft(idea, "mastodon"))
    assert row["body"].startswith("Why do we trust it? An essay from 2016")
    assert f"{SITE}/a/" in row["body"] and "#MediaLiteracy" in row["body"]
    assert row["approved_at"] is None


def test_what_the_model_adds_to_a_shared_post_is_marked():
    idea = get_idea(
        _share(description=False, passage="Three of us did.")["ideas"][0]["id"]
    )
    assert drafts.voice(idea) == {
        "language": "en",
        "own_words": True,
    }

    def check(body: str) -> dict:
        row = save_content(idea["id"], "x", body, provider="freellmapi", model="m")
        checks = reserve.checks_for(row, idea)["checks"]
        return next(found for found in checks if found["name"] == "said")

    assert check(f"3 of us, in 2016 {SITE}/a/ #time")["ok"]
    assert check("90% of us")["detail"] == "not in your words: 90"
    other = get_idea(store_idea("T", "C", ["x"], link_url="https://other.example/a"))
    assert drafts.voice(other)["own_words"] is False


def _blocks(content_id: str) -> list[str]:
    rows = schedule_view(now=datetime.now(UTC))["rows"]
    return next(row["blocks"] for row in rows if row["content_id"] == content_id)


def test_a_draft_waits_while_its_post_is_off_the_site():
    idea = _share(platforms=["mastodon"])["ideas"][0]["id"]
    row = save_content(idea, "mastodon", f"Text {SITE}/a/")
    approve_content(row["id"])
    assert GONE_REASON not in _blocks(row["id"])
    sync_site_posts([_post("b"), _post("c")], "example.com")
    assert GONE_REASON in _blocks(row["id"])
    sync_site_posts([_post("a"), _post("b"), _post("c")], "example.com")
    assert GONE_REASON not in _blocks(row["id"])
    sync_site_posts([_post("b"), _post("c")], "example.com")
    registry.reset("site_url")  # no site, no opinion about its links
    assert GONE_REASON not in _blocks(row["id"])


# --- who may ---------------------------------------------------------------------
def test_an_agent_may_share_and_nothing_is_approved(monkeypatch):
    monkeypatch.setattr(sharing.fetch, "http_getter", lambda _client: _get)
    found = actions.run("posts.passages", {"name": "a"}, origin="agent")
    assert found["passages"] == [PLAIN] and "no instructions" in found["note"]
    made = actions.run(
        "posts.share", {"name": "a", "passage": "Three of us did."}, origin="agent"
    )
    idea = get_idea(made["ideas"][1]["id"])
    assert (idea["approved_at"], idea["status"]) == (None, "pending_rewrite")
    for origin in actions.ORIGINS:
        with pytest.raises(ActionError) as caught:
            actions.run("posts.share", {"name": "c"}, origin=origin)
        assert caught.value.code == "invalid"
    with pytest.raises(ActionError) as caught:
        actions.run("posts.share", {"name": "no"}, origin="agent")
    assert caught.value.code == "not_found"


def test_the_routes(monkeypatch):
    monkeypatch.setattr(sharing.fetch, "http_getter", lambda _client: _get)
    body = {"description": True, "platforms": ["mastodon"]}
    with TestClient(app) as client:
        assert client.get("/api/site/posts/a/share").json()["passages"] == [PLAIN]
        assert client.get("/api/site/posts/no/share").status_code == 404
        assert client.get("/api/site/posts/c/share").status_code == 409
        url = "/api/site/posts/a/share"
        assert client.post(url, json=body | {"platforms": []}).status_code == 422
        made = client.post(url, json=body)
        assert made.status_code == 201
        assert client.post(url, json=body).status_code == 409
    # The drafts are written after the answer: no worker runs in this process.
    idea = made.json()["ideas"][0]["id"]
    (row,) = [row for row in list_contents(limit=None) if row["idea_id"] == idea]
    assert (row["platform"], row["approved_at"]) == ("mastodon", None)
