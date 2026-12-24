"""M39S1: a pasted text is read into a new idea, and its drafts write themselves.

* Reading stores nothing: link, tags, brands, match, category, platforms.
* A referral link is never read into a category without ``#ad``.
* Joining a campaign happens only when asked for.
* The job writes unapproved drafts; giving up is said on Today.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import quick, worker, writing
from autonomedia.core import jobs
from autonomedia.core.config import registry
from autonomedia.core.database import (
    archive_idea,
    close_connection,
    create_brand,
    get_contents,
    get_idea,
    get_pool,
    init_db,
    join_campaign,
    store_idea,
    update_category,
)
from autonomedia.core.idea_kind import IDEA_CONTENT_MAX_CHARS
from autonomedia.rail import rail_payload
from autonomedia.web.main import app

LINK = "https://app.grass.io/register?referralCode=SRoI"


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "quick.db"))
    init_db()
    registry.save({"publishable_platforms": ["mastodon", "x"]})
    try:
        yield
    finally:
        close_connection()


@pytest.fixture
def client():
    with TestClient(app) as found:
        yield found


def grass(text: str = "Old words.", **fields) -> str:
    return store_idea("Grass Ref", text, ["x"], category="RefLink", **fields)


@pytest.mark.parametrize(
    ("text", "content", "link"),
    [
        ("Words. https://a.io/b", "Words.", "https://a.io/b"),
        ("Words.\nhttps://a.io/b\n#One #Two", "Words.", "https://a.io/b"),
        ("My link: https://a.io/b.", "My link:", "https://a.io/b"),
        ("https://a.io/b Words here", "Words here", "https://a.io/b"),
        (
            "See https://a.io/b for more",
            "See https://a.io/b for more",
            "https://a.io/b",
        ),
        ("https://a.io/b", "", "https://a.io/b"),
        ("Words only", "Words only", None),
        ("", "", None),
    ],
)
def test_the_link_leaves_the_text_when_it_stands_apart(text, content, link) -> None:
    found = quick.read(text)
    assert (found["content"], found["link_url"]) == (content, link)


@pytest.mark.parametrize(
    ("text", "content", "tags"),
    [
        ("Done. #One #two", "Done.", ["#One", "#two"]),
        ("I like #Crypto", "I like #Crypto", ["#Crypto"]),
        ("On #VPS\n\n#One #one", "On #VPS", ["#VPS", "#One"]),
        ("Ranked #1 at https://a.io/#top today", None, []),
    ],
)
def test_tags_are_found_and_a_closing_row_leaves_the_text(text, content, tags) -> None:
    found = quick.read(text)
    assert found["hashtags"] == tags
    assert found["content"] == (text if content is None else content)


def test_the_same_link_finds_the_campaign_and_its_category() -> None:
    ids = [grass(link_url=LINK), grass(link_url=LINK)]
    other = grass("Not joined.", link_url="https://elsewhere.io")
    join_campaign(ids)
    found = quick.read(f"New angle. {LINK.replace('https', 'http')}/")
    assert set(found["campaign"]["idea_ids"]) == set(ids) and other not in ids
    assert (found["topic"], found["category"]) == ("Grass Ref", "RefLink")
    assert set(found["platforms"]) == {"mastodon", "x", "threads", "bluesky"}
    archive_idea(other)
    for idea_id in ids:
        archive_idea(idea_id)
    assert quick.read(f"New. {LINK}")["campaign"] is None


def test_a_brand_becomes_its_token_and_finds_its_topic() -> None:
    create_brand("grass", "Grass")
    idea_id = grass()
    typed = quick.read("I run @grass at home with @nobody.")
    assert typed["content"] == "I run {{brand:grass}} at home with @nobody."
    assert typed["unknown_handles"] == ["@nobody"]
    assert typed["campaign"] == {
        "topic": "Grass Ref",
        "idea_ids": [idea_id],
        "category": "RefLink",
    }
    # Naming a brand is no referral: its category comes only with joining.
    assert (typed["topic"], typed["category"]) == ("Grass", "idea")
    # A plain name finds the topic but stays as written; a common word does not.
    named = quick.read("I run Grass at home.")
    assert named["content"] == "I run Grass at home." and named["campaign"]
    assert quick.read("The grass is wet.")["campaign"] is None


def test_an_unknown_referral_link_still_carries_ad() -> None:
    assert quick.read("Join me. https://new.io/?ref=me")["category"] == "RefLink"
    assert quick.read("Join me. https://new.io/invite/me")["category"] == "RefLink"

    update_category("RefLink", disclose=False)
    assert quick.read("Join me. https://new.io/?ref=me")["category"] == "RefLink"
    plain = quick.read("I wrote this. https://new.io/post?page=2")
    assert plain["category"] == "idea"
    assert set(plain["platforms"]) == {"mastodon", "x"}  # the ones switched on


def test_the_first_words_are_the_topic() -> None:
    assert quick.read("Short one. And more.")["topic"] == "Short one"
    topic = quick.read("word " * 40)["topic"]
    assert len(topic) <= quick.TOPIC_CHARS + 1 and topic.endswith("word…")


def test_reading_stores_nothing(client) -> None:
    before = get_pool().total_changes
    answer = client.post("/api/ideas/read", json={"text": f"Hi. {LINK} #Tag"})
    assert answer.status_code == 200 and answer.json()["link_url"] == LINK
    assert get_pool().total_changes == before
    too_long = client.post(
        "/api/ideas/read", json={"text": "x" * (IDEA_CONTENT_MAX_CHARS + 1)}
    )
    assert too_long.status_code == 422


def _create(client, **fields):
    body = {"topic": "Grass Ref", "content": "New.", "platforms": ["mastodon", "x"]}
    return client.post("/api/ideas", json={**body, **fields})


def test_create_joins_only_when_asked(client) -> None:
    old = grass()
    alone = _create(client).json()["idea_id"]
    assert (get_idea(alone) or {})["campaign_id"] is None
    joined = _create(client, join_ideas=[old]).json()["idea_id"]
    campaign = (get_idea(joined) or {})["campaign_id"]
    assert campaign and campaign == (get_idea(old) or {})["campaign_id"]
    count = len(client.get("/api/ideas").json())
    assert _create(client, join_ideas=["nope"]).status_code == 422
    assert len(client.get("/api/ideas").json()) == count


def test_the_drafts_are_written_and_wait_for_approval(client) -> None:
    idea_id = _create(client).json()["idea_id"]
    assert client.post(f"/api/ideas/{idea_id}/write").json() == {"queued": True}
    # No worker in this process: the request's own background wrote them.
    drafts = get_contents(idea_id)
    assert {row["platform"] for row in drafts} == {"mastodon", "x"}
    assert not any(row["approved_at"] for row in drafts)
    assert writing.writing_now() == [] and writing.stuck() == []
    assert client.post("/api/ideas/nope/write").status_code == 404


def test_giving_up_is_said_until_there_is_a_draft(monkeypatch) -> None:
    idea_id = store_idea("One", "Words.", ["mastodon", "x"])
    real = writing.ensure_draft

    async def broken(idea, platform):
        if platform == "x":
            raise RuntimeError("no model")
        return await real(idea, platform) if working else await broken(idea, "x")

    working = False
    monkeypatch.setattr(writing, "ensure_draft", broken)
    assert writing.queue(idea_id) and not writing.queue(idea_id)  # once at a time
    assert rail_payload()["background"]["writing"] == [idea_id]
    for _ in range(jobs.MAX_ATTEMPTS):
        get_pool().execute("UPDATE jobs SET run_after = '2000-01-01'")
        get_pool().commit()
        assert asyncio.run(worker.run_one(writing.JOB_KIND))
    assert not asyncio.run(worker.run_one(writing.JOB_KIND))
    assert writing.stuck() == [idea_id]
    assert "unwritten" in {card["key"] for card in rail_payload()["needs"]}
    later = datetime.now(UTC) + timedelta(days=writing.STUCK_DAYS + 1)
    assert writing.stuck(later) == []

    # One platform works: its draft stays, though the job failed for the other.
    working = True
    writing.queue(idea_id)
    asyncio.run(worker.run_one(writing.JOB_KIND))
    assert [row["platform"] for row in get_contents(idea_id)] == ["mastodon"]
    assert writing.stuck() == []


def test_an_archived_idea_gets_no_drafts() -> None:
    idea_id = store_idea("One", "Words.", ["mastodon"])
    writing.queue(idea_id)
    archive_idea(idea_id)
    asyncio.run(worker.run_one(writing.JOB_KIND))
    assert get_contents(idea_id) == []
