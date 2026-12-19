"""Contract tests for the compose-only scheduler (M18S1/M18S2).

A green, verified platform stores the idea's draft and records exactly one
successful attempt carrying that draft's id. Non-green connections, unverified
platforms and missing profiles skip without history; a handler exception
records a failed attempt and never propagates out of ``process_idea``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import scheduler
from autonomedia.browser.session import write_session
from autonomedia.content.render import MODEL, PROVIDER, render_draft
from autonomedia.core import sessions
from autonomedia.core.config import settings
from autonomedia.core.database import (
    approve_idea,
    close_connection,
    get_idea,
    get_pool,
    get_post_history,
    init_db,
    latest_content,
    save_content,
    store_idea,
)
from autonomedia.core.platform.base import ProfileMissing
from autonomedia.core.status import (
    COMPOSED,
    FAILED,
    NEEDS_REVIEW,
    READY_TO_POST,
)
from autonomedia.web.main import app


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Point the database and the browser profiles at throwaway paths."""
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "compose.db"))
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    init_db()
    try:
        yield get_pool()
    finally:
        close_connection()


@pytest.fixture
def client(db) -> TestClient:
    """HTTP client sharing the throwaway database from ``db``."""
    return TestClient(app)


@pytest.fixture
def no_sleep(monkeypatch):
    async def _sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(scheduler.compose.asyncio, "sleep", _sleep)


@pytest.fixture
def handlers(monkeypatch):
    """A handler registry that records the text and profile each handler got."""
    calls: dict[str, list[tuple[str | None, str, str]]] = {}

    def register(
        platform: str,
        *,
        error: Exception | None = None,
        missing: bool = False,
        observed: str | None = None,
    ):
        class FakeHandler:
            def __init__(self, browser_data_dir, *, task_id=None):
                self.browser_data_dir = browser_data_dir
                self.task_id = task_id

            async def compose(self, text, options=None):
                calls.setdefault(platform, []).append(
                    (self.browser_data_dir, str(self.task_id), text)
                )
                if missing:
                    raise ProfileMissing(f"{platform}: profile missing")
                if error is not None:
                    raise error
                read_back = text if observed is None else observed
                evidence_path = f"storage/screenshots/{platform}_{self.task_id}.png"
                return {
                    "status": "composed",
                    "content": text,
                    "platform": platform,
                    "character_count": len(text),
                    "observed_text": read_back,
                    "evidence_path": evidence_path,
                    "text_matches": " ".join(read_back.split())
                    == " ".join(text.split()),
                }

        monkeypatch.setitem(scheduler.HANDLERS, platform, FakeHandler)

    return calls, register


def _green(platform: str, *, now: datetime | None = None) -> None:
    write_session(settings.profile_dir(platform), "@operator", now=now)


def _attempts(db, idea_id: str) -> list[dict]:
    rows = db.execute(
        "SELECT content_id, status, error_log, observed_text, evidence_path "
        "FROM post_history WHERE idea_id = ? ORDER BY id",
        (idea_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _draft_count(db, idea_id: str, platform: str) -> int:
    return db.execute(
        "SELECT COUNT(*) FROM contents WHERE idea_id = ? AND platform = ?",
        (idea_id, platform),
    ).fetchone()[0]


def _queued_idea(
    platforms: list[str], *, verified: bool = True, content: str = "Base content"
) -> dict:
    idea_id = store_idea("topic", content, platforms)
    if verified:
        for platform in platforms:
            approve_idea(idea_id, platform)
    return get_idea(idea_id)


async def test_green_verified_platform_composes_the_stored_draft(db, handlers):
    calls, register = handlers
    register("mastodon")
    _green("mastodon")
    idea = _queued_idea(["mastodon"])

    result = await scheduler.compose_platform(idea, "mastodon")

    assert result is True
    assert calls["mastodon"] == [
        (str(settings.profile_dir("mastodon")), idea["id"], "Base content")
    ]
    draft = latest_content(idea["id"], "mastodon")
    assert (draft["provider"], draft["model"]) == (PROVIDER, MODEL)
    attempts = _attempts(db, idea["id"])
    assert len(attempts) == 1
    assert attempts[0] == {
        "content_id": draft["id"],
        "status": COMPOSED,
        "error_log": None,
        "observed_text": "Base content",
        "evidence_path": f"storage/screenshots/mastodon_{idea['id']}.png",
    }
    assert get_idea(idea["id"])["status"] == READY_TO_POST


async def test_same_stored_draft_is_not_typed_twice(db, handlers):
    calls, register = handlers
    register("mastodon")
    _green("mastodon")
    idea = _queued_idea(["mastodon"])

    assert await scheduler.compose_platform(idea, "mastodon") is True
    assert await scheduler.compose_platform(idea, "mastodon") is True

    assert len(calls["mastodon"]) == 1
    assert [row["status"] for row in get_post_history(idea["id"])] == [COMPOSED]
    assert get_idea(idea["id"])["status"] == READY_TO_POST


@pytest.mark.parametrize("state", ["missing-profile", "refused"])
async def test_an_unusable_session_skips_without_touching_history(db, handlers, state):
    calls, register = handlers
    register("mastodon")
    if state == "refused":  # a probe the platform refused: reconnect first
        _green("mastodon", now=datetime.now(UTC) - timedelta(hours=2))
        sessions.record_probes([{"platform": "mastodon", "live": False}])
    idea = _queued_idea(["mastodon"])

    result = await scheduler.compose_platform(idea, "mastodon")

    assert result is False
    assert calls == {}
    assert get_post_history(idea["id"]) == []
    assert latest_content(idea["id"], "mastodon") is None


async def test_unverified_platform_is_not_composed(db, handlers):
    calls, register = handlers
    register("mastodon")
    _green("mastodon")
    idea = _queued_idea(["mastodon"], verified=False)

    result = await scheduler.compose_platform(idea, "mastodon")

    assert result is False
    assert calls == {}
    assert latest_content(idea["id"], "mastodon") is None


async def test_require_verified_false_composes_an_unverified_platform(db, handlers):
    calls, register = handlers
    register("mastodon")
    _green("mastodon")
    idea = _queued_idea(["mastodon"], verified=False)

    result = await scheduler.compose_platform(idea, "mastodon", require_verified=False)

    assert result is True
    assert calls["mastodon"][0][2] == "Base content"
    assert [row["status"] for row in get_post_history(idea["id"])] == [COMPOSED]


async def test_handler_exception_records_a_failed_attempt_and_returns_false(
    db, handlers
):
    _calls, register = handlers
    register("mastodon", error=RuntimeError("composer crashed"))
    _green("mastodon")
    idea = _queued_idea(["mastodon"])

    result = await scheduler.compose_platform(idea, "mastodon")

    assert result is False
    draft = latest_content(idea["id"], "mastodon")
    attempts = _attempts(db, idea["id"])
    assert len(attempts) == 1
    assert (attempts[0]["status"], attempts[0]["error_log"]) == (
        FAILED,
        "composer crashed",
    )
    assert attempts[0]["content_id"] == draft["id"]
    assert attempts[0]["observed_text"] is None
    assert attempts[0]["evidence_path"] is None
    assert get_idea(idea["id"])["status"] == READY_TO_POST


async def test_missing_profile_is_a_skip_not_a_failed_attempt(db, handlers):
    _calls, register = handlers
    register("mastodon", missing=True)
    _green("mastodon")
    idea = _queued_idea(["mastodon"])

    result = await scheduler.compose_platform(idea, "mastodon")

    assert result is False
    assert get_post_history(idea["id"]) == []


async def test_process_idea_keeps_going_after_one_platform_fails(
    db, handlers, no_sleep
):
    calls, register = handlers
    register("mastodon", error=RuntimeError("boom"))
    register("linkedin")
    _green("mastodon")
    _green("linkedin")
    idea = _queued_idea(["mastodon", "linkedin"])

    await scheduler.process_idea(idea)

    assert list(calls) == ["mastodon", "linkedin"]
    history = {row["platform"]: row["status"] for row in get_post_history(idea["id"])}
    assert history == {"mastodon": FAILED, "linkedin": COMPOSED}
    assert get_idea(idea["id"])["status"] == READY_TO_POST


async def test_process_idea_explicit_platforms_bypass_the_verified_check(
    db, handlers, no_sleep
):
    calls, register = handlers
    register("mastodon")
    register("linkedin")
    _green("mastodon")
    _green("linkedin")
    idea = _queued_idea(["mastodon", "linkedin"], verified=False)

    await scheduler.process_idea(idea, platforms=["mastodon"])

    assert list(calls) == ["mastodon"]
    assert [row["platform"] for row in get_post_history(idea["id"])] == ["mastodon"]
    assert get_idea(idea["id"])["status"] == NEEDS_REVIEW


async def test_existing_draft_is_reused_byte_for_byte(db, handlers):
    calls, register = handlers
    register("mastodon")
    _green("mastodon")
    idea = _queued_idea(["mastodon"])
    edited = "operator edited draft\nsecond line\n"
    saved = save_content(idea["id"], "mastodon", edited)

    assert await scheduler.compose_platform(idea, "mastodon") is True

    assert calls["mastodon"][0][2] == edited
    assert latest_content(idea["id"], "mastodon")["id"] == saved["id"]
    assert _draft_count(db, idea["id"], "mastodon") == 1


async def test_composer_mismatch_is_recorded_and_warned(db, handlers, caplog):
    _calls, register = handlers
    register("mastodon", observed="Base")
    _green("mastodon")
    idea = _queued_idea(["mastodon"])
    caplog.set_level(logging.WARNING, logger="autonomedia.scheduler")

    assert await scheduler.compose_platform(idea, "mastodon") is True

    attempt = _attempts(db, idea["id"])[0]
    assert attempt["status"] == COMPOSED
    assert attempt["observed_text"] == "Base"
    assert attempt["evidence_path"] == f"storage/screenshots/mastodon_{idea['id']}.png"
    assert "composer text differs from the stored draft" in caplog.text


@pytest.mark.parametrize("platform", ["mastodon", "linkedin", "x"])
async def test_preview_renders_the_draft_the_scheduler_composes(
    db, handlers, client, platform
):
    calls, register = handlers
    register(platform)
    _green(platform)
    content = "  Hook line\n\nbody #Build  "
    idea = _queued_idea([platform], content=content)
    endpoint = f"/api/ideas/{idea['id']}/preview"

    first = client.post(endpoint, json={"platforms": [platform]})
    assert first.status_code == 200
    preview = first.json()["results"][platform]["rewrite"]
    stored = latest_content(idea["id"], platform)

    assert preview == render_draft(platform, content)
    assert stored["body"] == preview
    assert _draft_count(db, idea["id"], platform) == 1

    second = client.post(endpoint, json={"platforms": [platform]})
    assert second.json()["results"][platform]["rewrite"] == preview
    assert _draft_count(db, idea["id"], platform) == 1

    edited = "operator edited draft\nsecond line\n"
    edited_row = save_content(idea["id"], platform, edited)
    third = client.post(endpoint, json={"platforms": [platform]})
    assert third.json()["results"][platform]["rewrite"] == edited
    assert latest_content(idea["id"], platform)["id"] == edited_row["id"]
    assert _draft_count(db, idea["id"], platform) == 2

    assert await scheduler.compose_platform(idea, platform) is True
    assert calls[platform][0][2] == edited
    assert latest_content(idea["id"], platform)["id"] == edited_row["id"]
