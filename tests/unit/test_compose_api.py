"""Contract tests for /api/ideas/{id}/compose: type a draft, never publish.

The composer-check rail is two reads and one write-free POST: the POST types the
stored draft into the platform composer and then reports the attempt row the
handler recorded, and the two GETs replay that row plus its screenshot. These
tests pin the observable payload, the four refusal gates, and the evidence
confinement; the browser itself is always stubbed.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import autonomedia.publish.browser_flow as browser_flow
import autonomedia.publish.run as publish_module
from autonomedia.core import database, sessions
from autonomedia.core.status import COMPOSED, EXPIRED, FAILED, GREEN
from autonomedia.web.main import app
from autonomedia.web.routers import compose as compose_router

DRAFT_BODY = "Line one\nline two"


def _state(status: str):
    """A stand-in for the one session truth, fixed at ``status``."""

    def state(platform: str, **_kwargs) -> dict:
        return {"platform": platform, "status": status, "reason": f"test {status}"}

    return state


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    """Run every query against a throwaway database file."""
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "compose-api.db"))
    database.close_connection()
    database.init_db()
    yield TestClient(app)
    database.close_connection()


@pytest.fixture
def composer(monkeypatch) -> list[dict[str, Any]]:
    """Green gate plus a composer double; return the calls it received."""
    calls: list[dict[str, Any]] = []

    async def fake_compose(idea, platform, *, require_verified=True):
        calls.append(
            {
                "idea_id": idea["id"],
                "platform": platform,
                "require_verified": require_verified,
            }
        )
        return True

    monkeypatch.setattr(sessions, "session_state", _state(GREEN))
    monkeypatch.setattr(compose_router, "compose_platform", fake_compose)
    return calls


def _seed_idea(topic: str = "Compose topic") -> str:
    return database.store_idea(topic, "Base content.", ["mastodon"])


def _seed_attempt(
    idea_id: str,
    *,
    platform: str = "mastodon",
    body: str = DRAFT_BODY,
    observed: str | None = "Line one line two",
    evidence_path: str | None = None,
    success: bool = True,
    with_content: bool = True,
) -> dict[str, Any]:
    """Append a draft plus the compose row the handler would have recorded."""
    draft = database.save_content(idea_id, platform, body)
    database.record_compose(
        idea_id,
        platform,
        success=success,
        error=None if success else "composer exploded",
        content_id=draft["id"] if with_content else None,
        observed_text=observed,
        evidence_path=evidence_path,
    )
    return draft


def _post(client: TestClient, idea_id: str, platform: str = "mastodon"):
    return client.post(f"/api/ideas/{idea_id}/compose", json={"platform": platform})


def _get(client: TestClient, idea_id: str, platform: str = "mastodon"):
    return client.get(f"/api/ideas/{idea_id}/compose/{platform}")


def _evidence(client: TestClient, idea_id: str, platform: str = "mastodon"):
    return client.get(f"/api/ideas/{idea_id}/compose/{platform}/evidence.png")


# --- POST: the successful composer check ------------------------------------


@pytest.mark.parametrize(
    ("observed", "evidence_path", "expected_matches", "expects_url"),
    [
        ("Line one   line two", "storage/screenshots/shot.png", True, True),
        ("Line one is nowhere", None, False, False),
        (None, "storage/screenshots/shot.png", None, True),
    ],
    ids=["whitespace-reflow", "materially-different", "no-read-back"],
)
def test_post_reports_the_typed_attempt_and_its_evidence(
    client, composer, observed, evidence_path, expected_matches, expects_url
):
    idea_id = _seed_idea()
    draft = _seed_attempt(idea_id, observed=observed, evidence_path=evidence_path)

    response = _post(client, idea_id)

    assert response.status_code == 200
    payload = response.json()
    assert payload["idea_id"] == idea_id
    assert payload["platform"] == "mastodon"
    assert payload["dry_run"] is True
    assert payload["submitted"] is False
    assert payload["composed"] is True
    assert payload["draft"] == {"spec_id": draft["spec_id"], "body": DRAFT_BODY}
    assert payload["attempt"]["status"] == COMPOSED
    assert payload["attempt"]["error"] is None
    assert payload["attempt"]["observed_text"] == observed
    assert payload["attempt"]["evidence_path"] == evidence_path
    assert payload["attempt"]["text_matches"] is expected_matches
    if expects_url:
        assert payload["evidence_url"] == (
            f"/api/ideas/{idea_id}/compose/mastodon/evidence.png"
        )
    else:
        assert payload["evidence_url"] is None
    assert composer == [
        {
            "idea_id": idea_id,
            "platform": "mastodon",
            "require_verified": False,
        }
    ]


def test_post_does_not_claim_composed_when_the_composer_returned_false(
    client, composer, monkeypatch
):
    idea_id = _seed_idea()
    _seed_attempt(idea_id)

    async def refusing_compose(_idea, _platform, *, require_verified=True):
        return False

    monkeypatch.setattr(compose_router, "compose_platform", refusing_compose)

    response = _post(client, idea_id)

    assert response.status_code == 200
    payload = response.json()
    assert payload["attempt"]["status"] == COMPOSED
    assert payload["composed"] is False


def test_post_does_not_claim_composed_when_the_attempt_failed(client, composer):
    idea_id = _seed_idea()
    _seed_attempt(idea_id, success=False)

    response = _post(client, idea_id)

    assert response.status_code == 200
    payload = response.json()
    assert payload["attempt"]["status"] == FAILED
    assert payload["attempt"]["error"] == "composer exploded"
    assert payload["composed"] is False


# --- POST: the gates --------------------------------------------------------


def test_post_rejects_an_unknown_platform(client, composer):
    response = _post(client, "any-idea", platform="myspace")

    assert response.status_code == 404
    assert "unknown platform: myspace" in response.json()["detail"]
    assert composer == []


def test_post_rejects_an_unknown_idea(client, composer):
    response = _post(client, "missing-idea")

    assert response.status_code == 404
    assert "unknown idea: missing-idea" in response.json()["detail"]
    assert composer == []


def test_post_refuses_a_connection_that_is_not_green(client, composer, monkeypatch):
    monkeypatch.setattr(sessions, "session_state", _state(EXPIRED))
    idea_id = _seed_idea()

    response = _post(client, idea_id)

    assert response.status_code == 409
    assert "run `autonomedia connect mastodon` first" in response.json()["detail"]
    assert composer == []


def test_post_is_502_when_no_attempt_was_recorded(client, composer, monkeypatch):
    idea_id = _seed_idea()

    async def silent_compose(_idea, _platform, *, require_verified=True):
        return False

    monkeypatch.setattr(compose_router, "compose_platform", silent_compose)

    response = _post(client, idea_id)

    assert response.status_code == 502
    assert "did not record an attempt" in response.json()["detail"]


# --- GET: replay the stored state -------------------------------------------


def test_get_rejects_an_unknown_platform(client):
    response = _get(client, "any-idea", platform="myspace")

    assert response.status_code == 404
    assert "unknown platform: myspace" in response.json()["detail"]


def test_get_rejects_an_unknown_idea(client):
    response = _get(client, "missing-idea")

    assert response.status_code == 404
    assert "unknown idea: missing-idea" in response.json()["detail"]


def test_get_returns_an_empty_state_before_any_compose(client):
    idea_id = _seed_idea()

    response = _get(client, idea_id)

    assert response.status_code == 200
    payload = response.json()
    assert payload["dry_run"] is True
    assert payload["submitted"] is False
    assert payload["composed"] is False
    assert payload["draft"] is None
    assert payload["attempt"] is None
    assert payload["evidence_url"] is None


def test_get_returns_the_newest_attempt(client):
    idea_id = _seed_idea()
    _seed_attempt(idea_id, body="First draft.", observed="First read-back")
    _seed_attempt(idea_id, body="Second draft.", observed="Second read-back")

    response = _get(client, idea_id)

    assert response.status_code == 200
    payload = response.json()
    assert payload["draft"] == {"spec_id": "v2", "body": "Second draft."}
    assert payload["attempt"]["observed_text"] == "Second read-back"
    assert payload["attempt"]["status"] == COMPOSED


def test_get_ignores_attempt_rows_without_a_draft(client):
    idea_id = _seed_idea()
    draft = _seed_attempt(idea_id, observed="Kept read-back")
    database.record_compose(
        idea_id, "mastodon", success=False, error="composer never opened"
    )

    response = _get(client, idea_id)

    assert response.status_code == 200
    payload = response.json()
    assert payload["attempt"]["observed_text"] == "Kept read-back"
    assert payload["attempt"]["status"] == COMPOSED
    assert payload["draft"]["body"] == draft["body"]


# --- Evidence screenshot ----------------------------------------------------


def test_evidence_is_404_without_an_attempt(client):
    idea_id = _seed_idea()

    assert _evidence(client, idea_id).status_code == 404


def test_evidence_is_404_when_the_attempt_has_no_screenshot(client):
    idea_id = _seed_idea()
    _seed_attempt(idea_id, evidence_path=None)

    assert _evidence(client, idea_id).status_code == 404


def test_evidence_refuses_a_path_outside_the_evidence_dir(
    client, tmp_path, monkeypatch
):
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"not a screenshot")
    monkeypatch.setattr(compose_router, "EVIDENCE_DIR", evidence_root)
    idea_id = _seed_idea()
    _seed_attempt(idea_id, evidence_path=str(evidence_root / ".." / "secret.txt"))

    response = _evidence(client, idea_id)

    assert response.status_code == 404


def test_evidence_is_404_for_a_plain_post_row(client, tmp_path, monkeypatch):
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    screenshot = evidence_root / "plain.png"
    screenshot.write_bytes(b"png")
    monkeypatch.setattr(compose_router, "EVIDENCE_DIR", evidence_root)
    idea_id = _seed_idea()
    _seed_attempt(idea_id, evidence_path=str(screenshot), with_content=False)

    assert _evidence(client, idea_id).status_code == 404


def test_evidence_serves_a_screenshot_inside_the_evidence_dir(
    client, tmp_path, monkeypatch
):
    evidence_root = tmp_path / "evidence"
    evidence_root.mkdir()
    screenshot = evidence_root / "shot.png"
    screenshot.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    monkeypatch.setattr(compose_router, "EVIDENCE_DIR", evidence_root)
    idea_id = _seed_idea()
    _seed_attempt(idea_id, evidence_path=str(screenshot))

    response = _evidence(client, idea_id)

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == b"\x89PNG\r\n\x1a\nfake"


# --- Never publish ----------------------------------------------------------
# compose.py imports no publish symbol, so these tripwires guard the module
# attribute a future lazy call would have to go through.


def test_compose_endpoints_never_reach_the_publish_path(client, composer, monkeypatch):
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("composing must never publish")

    monkeypatch.setattr(publish_module, "run_publish", forbidden)
    monkeypatch.setattr(browser_flow, "_publish_button", forbidden)
    idea_id = _seed_idea()
    _seed_attempt(idea_id)

    assert _post(client, idea_id).status_code == 200
    assert _get(client, idea_id).status_code == 200
