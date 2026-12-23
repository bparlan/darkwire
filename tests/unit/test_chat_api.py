"""M30S1: the /api/chat routes (gateway mocked)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from autonomedia.ai import freellmapi
from autonomedia.core.database import close_connection, init_db
from autonomedia.observe import store
from autonomedia.web.app import app

PROPOSE = {
    "answer": "I would set the window.",
    "proposals": [
        {
            "action": "settings.set",
            "input": {"key": "posting_windows", "value": "09:00-11:00"},
        }
    ],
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


def _gateway_on(monkeypatch, reply: dict[str, Any]) -> None:
    async def complete(system: str, user: str, **_: Any) -> str:
        return json.dumps(reply)

    monkeypatch.setattr(freellmapi, "enabled", lambda: True)
    monkeypatch.setattr(freellmapi, "complete", complete)


def test_off_by_default(client):
    assert client.get("/api/chat/status").json() == {"enabled": False}
    answer = client.post(
        "/api/chat", json={"messages": [{"role": "user", "content": "hi"}]}
    )
    assert answer.status_code == 503


def test_ask_confirm_and_dismiss(client, monkeypatch):
    _gateway_on(monkeypatch, PROPOSE)

    reply = client.post(
        "/api/chat", json={"messages": [{"role": "user", "content": "set my window"}]}
    ).json()
    (card,) = reply["proposals"]
    waiting = client.get("/api/chat/proposals").json()
    assert waiting["count"] == 1
    assert waiting["proposals"][0]["says"] == card["says"]
    assert (
        card["says"]["title"] == card["title"] == "Change the setting Posting windows"
    )

    confirmed = client.post(f"/api/chat/proposals/{card['id']}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["card"]["status"] == "accepted"
    assert client.post(f"/api/chat/proposals/{card['id']}/dismiss").status_code == 409

    second = client.post(
        "/api/chat", json={"messages": [{"role": "user", "content": "again"}]}
    ).json()["proposals"][0]
    assert client.post(f"/api/chat/proposals/{second['id']}/dismiss").status_code == 200
    assert client.get("/api/chat/proposals").json()["count"] == 0


def test_rule_cards_are_not_chat_proposals(client):
    store.sync_cards(
        [
            {
                "key": "window::posting_windows",
                "rule": "window",
                "title": "t",
                "action": "settings.set",
                "input": {"key": "posting_windows", "value": "09:00-11:00"},
                "score": 1,
            }
        ]
    )
    card_id = store.list_cards()[0]["id"]

    assert client.post(f"/api/chat/proposals/{card_id}/confirm").status_code == 404


def test_bad_thread_and_gateway_failure(client, monkeypatch):
    _gateway_on(monkeypatch, PROPOSE)
    bad = client.post(
        "/api/chat", json={"messages": [{"role": "system", "content": "x"}]}
    )
    assert bad.status_code == 422

    async def broken(*args: Any, **kwargs: Any) -> str:
        raise TimeoutError("slow")

    monkeypatch.setattr(freellmapi, "complete", broken)
    failed = client.post(
        "/api/chat", json={"messages": [{"role": "user", "content": "x"}]}
    )
    assert failed.status_code == 502
