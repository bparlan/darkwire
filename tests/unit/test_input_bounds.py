"""Audit v2.0 D5: the API refuses values that would break a view or flood a row."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import scheduler
from autonomedia.core.database import init_db, save_content, store_idea
from autonomedia.core.idea_kind import LIFETIME_DAYS_LIMIT
from autonomedia.web.main import app
from autonomedia.web.validation import DRAFT_BODY_MAX_CHARS, REASON_MAX_CHARS

FIRST = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def client():
    init_db()
    return TestClient(app)


def _idea(**overrides):
    return {"topic": "Topic", "content": "Base text.", "platforms": ["mastodon"]} | (
        overrides
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"lifetime_days": LIFETIME_DAYS_LIMIT + 1},
        {"lifetime_days": 1e9},
        {"topic": ""},
        {"content": ""},
    ],
)
def test_a_new_idea_out_of_bounds_is_refused(client, overrides):
    assert client.post("/api/ideas", json=_idea(**overrides)).status_code == 422


def test_a_new_idea_at_the_lifetime_limit_is_accepted(client):
    response = client.post("/api/ideas", json=_idea(lifetime_days=LIFETIME_DAYS_LIMIT))
    assert response.status_code == 201


def test_a_policy_past_the_lifetime_limit_is_refused(client):
    idea_id = store_idea("Topic", "Base text.", ["mastodon"])
    response = client.post(
        f"/api/ideas/{idea_id}/policy",
        json={"cooldown_hours": 24, "lifetime_days": LIFETIME_DAYS_LIMIT + 1},
    )
    assert response.status_code == 422


def test_a_draft_body_past_the_limit_is_refused(client):
    idea_id = store_idea("Topic", "Base text.", ["mastodon"])
    save_content(idea_id, "mastodon", "Draft body.")
    response = client.put(
        f"/api/contents/{idea_id}/mastodon",
        json={"body": "x" * (DRAFT_BODY_MAX_CHARS + 1)},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "path", ["/api/schedule/halt", "/api/first-post/mastodon/unconfirm"]
)
def test_a_reason_past_the_limit_is_refused(client, path):
    response = client.post(path, json={"reason": "x" * (REASON_MAX_CHARS + 1)})
    assert response.status_code == 422


@pytest.mark.parametrize("stored", [1e9, float("inf"), float("nan")])
def test_a_stored_huge_lifetime_is_clamped_not_an_overflow(stored):
    expires = scheduler.lifetime_expires_at(
        {"lifetime_days": stored, "idea_first_published_at": FIRST}
    )
    assert expires == datetime(2026, 1, 1, tzinfo=UTC) + timedelta(
        days=LIFETIME_DAYS_LIMIT
    )
