"""Audit v2.0 C3: internal error text reaches the log, never the page."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from autonomedia import calendar
from autonomedia.core.database import init_db, store_idea
from autonomedia.web.main import app
from autonomedia.web.routers import preview, timeline

SECRET_TRACE = "Traceback: /Users/operator/devcode/secret.py line 1"


@pytest.fixture
def client():
    init_db()
    return TestClient(app)


@pytest.mark.parametrize("path", ["/api/forecast", "/api/calendar"])
def test_a_failed_forecast_answers_a_generic_detail(client, monkeypatch, caplog, path):
    async def broken(days, *, fresh=False):
        raise RuntimeError(f"forecast failed: {SECRET_TRACE}")

    monkeypatch.setattr(timeline, "future", broken)
    monkeypatch.setattr(calendar.timeline, "future", broken)
    with caplog.at_level(logging.ERROR):
        response = client.get(path)

    assert response.status_code == 500
    assert response.json()["detail"] == timeline.FORECAST_FAILED_DETAIL
    assert SECRET_TRACE not in response.text
    assert SECRET_TRACE in caplog.text


def test_a_failed_preview_answers_a_generic_error(client, monkeypatch, caplog):
    idea_id = store_idea("topic", "Base content.", ["mastodon"])

    async def broken(idea, platform):
        raise RuntimeError(f"gateway said {SECRET_TRACE}")

    monkeypatch.setattr(preview, "ensure_draft", broken)
    with caplog.at_level(logging.ERROR):
        response = client.post(f"/api/ideas/{idea_id}/preview", json={})

    assert response.status_code == 200
    result = response.json()["results"]["mastodon"]
    assert result == {"status": "failed", "error": preview.PREVIEW_FAILED_DETAIL}
    assert SECRET_TRACE not in response.text
    assert SECRET_TRACE in caplog.text
