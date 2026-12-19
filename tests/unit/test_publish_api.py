"""Unit tests for the content publish API.

The endpoint is the operator's only trigger. It must answer 202 without waiting
on a browser, refuse every unsafe state with its mapped 4xx, and hand the
background task the content id the preflight just approved.
"""

import pytest
from fastapi.testclient import TestClient

from autonomedia.browser.session import write_session
from autonomedia.core.config import settings
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    close_connection,
    get_post_history,
    init_db,
    pause_content,
    save_content,
    store_idea,
)
from autonomedia.web.main import app
from autonomedia.web.routers import publish as publish_router


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Run every query against a throwaway database file."""
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "publish-api.db"))
    monkeypatch.setenv("MASTODON_BROWSER_DATA_DIR", str(tmp_path / "mastodon"))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_MIN_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "0")
    monkeypatch.setenv("SCHED_GLOBAL_GAP_MINUTES", "0")
    init_db()
    try:
        yield
    finally:
        close_connection()


@pytest.fixture
def client(db) -> TestClient:
    return TestClient(app)


@pytest.fixture
def scheduled(monkeypatch) -> list[tuple[str, str]]:
    """Replace the browser-bound task with a recorder; return its calls."""
    calls: list[tuple[str, str]] = []

    def fake_run_publish(content_id: str, trigger: str = "manual") -> dict:
        calls.append((content_id, trigger))
        # Mirror the real task: winning the claim is what marks it in flight.
        assert claim_content_for_publish(content_id) is not None
        return {"outcome": "published"}

    monkeypatch.setattr(publish_router, "run_publish", fake_run_publish)
    return calls


def make_ready_content(
    *,
    idea_platforms: tuple[str, ...] = ("mastodon",),
    platform: str = "mastodon",
    approved: bool = True,
    green: bool = True,
) -> tuple[str, str]:
    idea_id = store_idea("topic", "Base content.", list(idea_platforms))
    if green:
        write_session(settings.profile_dir("mastodon"), "@operator")
    content_id = save_content(idea_id, platform, "First rendered draft.")["id"]
    if approved:
        approve_content(content_id)
    return idea_id, content_id


def test_publish_accepts_and_schedules_exactly_one_attempt(
    client: TestClient, scheduled: list[tuple[str, str]]
) -> None:
    _idea_id, content_id = make_ready_content()

    response = client.post(f"/api/contents/{content_id}/publish")

    assert response.status_code == 202
    assert response.json() == {
        "content_id": content_id,
        "status": "publishing",
        "attempt": "scheduled",
    }
    assert scheduled == [(content_id, "manual")]


@pytest.mark.parametrize("value", [None, "false", "0"])
def test_publish_rejects_when_kill_switch_is_off(
    client: TestClient,
    scheduled: list[tuple[str, str]],
    monkeypatch,
    value: str | None,
) -> None:
    _idea_id, content_id = make_ready_content()
    if value is None:
        monkeypatch.delenv("PUBLISH_ENABLED", raising=False)
    else:
        monkeypatch.setenv("PUBLISH_ENABLED", value)

    response = client.post(f"/api/contents/{content_id}/publish")

    assert response.status_code == 409
    assert "disabled" in response.json()["detail"]
    assert scheduled == []


def test_publish_rejects_unapproved_content(
    client: TestClient, scheduled: list[tuple[str, str]]
) -> None:
    _idea_id, content_id = make_ready_content(approved=False)

    response = client.post(f"/api/contents/{content_id}/publish")

    assert response.status_code == 409
    assert "not approved" in response.json()["detail"]
    assert scheduled == []


def test_publish_rejects_paused_content(
    client: TestClient, scheduled: list[tuple[str, str]]
) -> None:
    _idea_id, content_id = make_ready_content()
    pause_content(content_id)

    response = client.post(f"/api/contents/{content_id}/publish")

    assert response.status_code == 409
    assert "paused" in response.json()["detail"]
    assert scheduled == []


def test_publish_rejects_a_platform_not_enabled_in_settings(
    client: TestClient, scheduled: list[tuple[str, str]]
) -> None:
    _idea_id, content_id = make_ready_content(idea_platforms=("x",), platform="x")

    response = client.post(f"/api/contents/{content_id}/publish")

    assert response.status_code == 409
    assert "disabled in PUBLISH_PLATFORMS" in response.json()["detail"]
    assert scheduled == []


def test_publish_missing_content_is_not_found(
    client: TestClient, scheduled: list[tuple[str, str]]
) -> None:
    response = client.post("/api/contents/does-not-exist/publish")

    assert response.status_code == 404
    assert scheduled == []


def test_retry_requires_explicit_confirmation(
    client: TestClient, scheduled: list[tuple[str, str]]
) -> None:
    _idea_id, content_id = make_ready_content()

    refused = client.post(f"/api/contents/{content_id}/retry", json={})
    accepted = client.post(f"/api/contents/{content_id}/retry", json={"confirm": True})

    assert refused.status_code == 422
    assert accepted.status_code == 202
    assert scheduled == [(content_id, "manual-retry")]


def test_second_request_still_answers_accepted_but_cannot_claim_again(
    client: TestClient, scheduled: list[tuple[str, str]], monkeypatch
) -> None:
    idea_id, content_id = make_ready_content()

    def claiming_run_publish(content_id: str, trigger: str = "manual") -> dict:
        scheduled.append((content_id, trigger))
        claim_content_for_publish(content_id)
        return {"outcome": "published"}

    monkeypatch.setattr(publish_router, "run_publish", claiming_run_publish)
    first = client.post(f"/api/contents/{content_id}/publish")
    second = client.post(f"/api/contents/{content_id}/publish")

    assert first.status_code == 202
    assert second.status_code == 202
    assert scheduled == [(content_id, "manual"), (content_id, "manual")]
    attempts = [
        row for row in get_post_history(idea_id) if row["status"] == "attempting"
    ]
    assert len(attempts) == 1


# --- following a manual publish from the Contents page ---------------------------
def _approved_content(platform: str = "mastodon") -> tuple[str, str]:
    idea_id = store_idea("Topic", "Body", [platform])
    content_id = save_content(idea_id, platform, "Draft body.")["id"]
    approve_content(content_id)
    return idea_id, content_id


def test_attempt_status_is_empty_before_any_publish(client):
    _idea_id, content_id = _approved_content()
    assert client.get(f"/api/contents/{content_id}/publish").json() == {
        "content_id": content_id,
        "attempt": None,
    }


def test_attempt_status_follows_the_latest_publish_attempt(client):
    from autonomedia.core.database import finish_publish_attempt, record_compose
    from autonomedia.core.status import PUBLISHED

    idea_id, content_id = _approved_content()
    record_compose(idea_id, "mastodon", success=True, content_id=content_id)
    attempt_id = claim_content_for_publish(content_id)

    in_flight = client.get(f"/api/contents/{content_id}/publish").json()["attempt"]
    assert (in_flight["id"], in_flight["status"]) == (attempt_id, "attempting")

    finish_publish_attempt(
        attempt_id, content_id, PUBLISHED, url="https://m.example/@me/9"
    )
    done = client.get(f"/api/contents/{content_id}/publish").json()["attempt"]
    assert done["status"] == "published"
    assert done["published_url"] == "https://m.example/@me/9"


def test_a_composer_check_is_not_a_publish_attempt(client):
    from autonomedia.core.database import record_compose

    idea_id, content_id = _approved_content()
    record_compose(idea_id, "mastodon", success=True, content_id=content_id)

    assert client.get(f"/api/contents/{content_id}/publish").json()["attempt"] is None


def test_attempt_status_of_an_unknown_content_is_404(client):
    assert client.get("/api/contents/nope/publish").status_code == 404
