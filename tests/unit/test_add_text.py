"""M50S2: one more text for an idea; the texts take turns."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from autonomedia import campaigns
from autonomedia.core.database import (
    UnknownIdea,
    archive_idea,
    get_idea,
    get_pool,
    init_db,
    store_idea,
)
from autonomedia.web.main import app

LINK = "https://start.example.com/page"


@pytest.fixture(autouse=True)
def db():
    init_db()


def test_a_text_is_like_the_first_and_joined_to_it():
    first = store_idea(
        "Topic",
        "First words.",
        ["mastodon", "bluesky"],
        cooldown_hours=24 * 14,
        kind="recurring",
        category="SelfPromotion",
        link_url=LINK,
        hashtags=["#one"],
    )
    get_pool().execute("UPDATE ideas SET own_frequency = 1 WHERE id = ?", (first,))
    get_pool().commit()

    second = campaigns.add_text(first, "  İkinci metin.  ")

    a, b = get_idea(first), get_idea(second)
    same = ("topic", "platforms", "link_url", "type", "kind", "cooldown_hours")
    assert {key: b[key] for key in same} == {key: a[key] for key in same}
    assert json.loads(b["hashtags"]) == ["#one"]
    assert b["base_content"] == "İkinci metin."
    assert a["campaign_id"] == b["campaign_id"] is not None
    third = get_idea(campaigns.add_text(second, "Third."))
    assert third["campaign_id"] == a["campaign_id"]
    assert campaigns.offers() == []


def test_a_follower_follows_its_category_too():
    first = store_idea("T", "One.", ["x"], category="SelfPromotion", follow=True)
    second = get_idea(campaigns.add_text(first, "Two."))
    assert not second["own_frequency"]


def test_the_route_queues_its_drafts_and_refuses_nonsense():
    client = TestClient(app)
    first = store_idea("T", "One.", ["mastodon"])
    answer = client.post(f"/api/ideas/{first}/texts", json={"content": "Two."})
    assert answer.status_code == 201 and answer.json()["queued"] is True
    empty = client.post(f"/api/ideas/{first}/texts", json={"content": "  "})
    assert empty.status_code == 422
    missing = client.post("/api/ideas/nope/texts", json={"content": "Two."})
    assert missing.status_code == 404
    archive_idea(first)
    with pytest.raises(UnknownIdea):
        campaigns.add_text(first, "Three.")
