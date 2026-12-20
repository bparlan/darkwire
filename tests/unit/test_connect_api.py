"""M28S1: the /api/connect routes (operator origin; platform calls mocked)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia.connect import flows
from autonomedia.core.database import close_connection, init_db
from autonomedia.web.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "api.db"))
    init_db()
    try:
        yield TestClient(app)
    finally:
        close_connection()


def test_status_lists_every_platform_with_its_methods(client):
    answer = client.get("/api/connect/status")
    assert answer.status_code == 200
    rows = {row["platform"]: row for row in answer.json()["platforms"]}
    assert rows["lens"]["methods"] == ["wallet"]


def test_start_and_finish_run_as_the_operator(client, monkeypatch):
    async def fake_start(platform, method, params, **_):
        return {
            "flow_id": "f-1",
            "step": "open_url",
            "url": "https://x/auth",
            "platform": platform,
            "method": method,
            "params": params,
        }

    async def fake_finish(flow_id, params, **_):
        return {"platform": "mastodon", "connected": True, "detail": flow_id}

    monkeypatch.setattr(flows, "start", fake_start)
    monkeypatch.setattr(flows, "finish", fake_finish)

    started = client.post(
        "/api/connect/start",
        json={"platform": "mastodon", "method": "oauth", "instance": "example.social"},
    )
    assert started.status_code == 200
    assert started.json()["params"] == {"instance": "example.social"}
    done = client.post("/api/connect/finish", json={"flow_id": "f-1", "code": "abc"})
    assert done.json() == {"platform": "mastodon", "connected": True, "detail": "f-1"}


def test_action_errors_map_to_http_status(client):
    bad = client.post("/api/connect/start", json={"platform": "x", "method": "wallet"})
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "invalid"

    gone = client.post("/api/connect/finish", json={"flow_id": "nope", "code": "c"})
    assert gone.status_code == 404
    assert gone.json()["detail"]["code"] == "not_found"
