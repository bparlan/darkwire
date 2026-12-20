"""M29S1: the /api/suggestions routes (operator origin)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia.core import jobs
from autonomedia.core.database import close_connection, get_brand, init_db
from autonomedia.observe import job, store
from autonomedia.web.app import app

CARD = {
    "key": "brand:mastodon:acme@social.example",
    "rule": "brand",
    "platform": "mastodon",
    "title": "Add @acme@social.example to your brands?",
    "detail": "",
    "action": "brands.add",
    "input": {
        "key": "acme",
        "display_name": "Acme",
        "platform": "mastodon",
        "username": "@acme@social.example",
    },
    "evidence": {"mentions": 3},
    "score": 15,
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "api.db"))
    init_db()
    try:
        yield TestClient(app)
    finally:
        close_connection()


def _card_id() -> int:
    store.sync_cards([CARD])
    return int(store.list_cards()[0]["id"])


def test_list_accept_and_rail_count(client):
    card_id = _card_id()

    listed = client.get("/api/suggestions").json()
    assert [c["id"] for c in listed["suggestions"]] == [card_id]
    assert client.get("/api/rail").json()["counts"]["suggestions_open"] == 1

    answer = client.post(f"/api/suggestions/{card_id}/accept")
    assert answer.status_code == 200
    assert answer.json()["card"]["status"] == "accepted"
    assert get_brand("acme") is not None
    assert client.get("/api/rail").json()["counts"]["suggestions_open"] == 0


def test_dismiss_then_accept_conflicts(client):
    card_id = _card_id()

    assert client.post(f"/api/suggestions/{card_id}/dismiss").status_code == 200
    again = client.post(f"/api/suggestions/{card_id}/accept")
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "conflict"
    assert get_brand("acme") is None


def test_unknown_card_and_bad_status(client):
    assert client.post("/api/suggestions/42/dismiss").status_code == 404
    assert client.get("/api/suggestions?status=nope").status_code == 422


def test_read_now_queues_readable_platforms(client, monkeypatch):
    assert client.post("/api/suggestions/read").json()["queued"] == []
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "token")

    answer = client.post("/api/suggestions/read").json()

    assert answer["queued"] == ["mastodon"]
    assert [j["key"] for j in jobs.active(job.JOB_KIND)] == ["mastodon"]


def test_progress_route_and_the_off_switch(client):
    from autonomedia.core.config import registry

    data = client.get("/api/progress").json()
    assert data["show_progress"] is True
    assert {line["platform"] for line in data["ladder"]} >= {"mastodon"}
    assert data["quests"] == []
    assert data["scorecard"] == []

    registry.save({"show_progress": False})
    hidden = client.get("/api/progress").json()
    assert hidden["show_progress"] is False
    assert hidden["ladder"]  # the data still answers; the dashboard hides it
