"""End-to-end integration: real SQLite file, real compose-only runtime, no network.

M18S2 made the runtime compose-only and session-gated: a verified platform
composes only when its local profile has a green ``session.json``, and each
attempt appends one ``post_history`` row carrying the draft's ``content_id``.
These tests drive the shipped storage facade and both entry points against a
throwaway database and throwaway browser profiles, with recording handlers.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from autonomedia import run_manual, scheduler
from autonomedia.browser.session import write_session
from autonomedia.core import database
from autonomedia.core.platform.base import ProfileMissing
from autonomedia.core.status import COMPOSED, FAILED, POSTED, READY_TO_POST

# Newline plus a trailing period and final newline: an accidental strip or
# rewrite of the draft is caught, not just an altered first line.
BASE_CONTENT = "Integration draft line one.\nSecond line mentions the launch.\n"


def recording_handler(platform: str, *, failure: Exception | None = None) -> type:
    """Build a compose-only handler double that records typed drafts.

    ``failure`` makes ``compose`` raise after recording the attempt, so tests
    can prove the scheduler isolates failures.
    """

    class Handler:
        calls: list[str] = []

        def __init__(self, browser_data_dir, task_id=None, auth_token=None) -> None:
            self.browser_data_dir = browser_data_dir
            self.task_id = task_id
            self.auth_token = auth_token

        async def compose(self, content, options=None):
            Handler.calls.append(content)
            if failure is not None:
                raise failure
            return {"status": "composed"}

    return Handler


@pytest.fixture
def sqlite_db(tmp_path, monkeypatch) -> Iterator[None]:
    """Point the façade and browser profiles at throwaway paths."""
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "integration.db"))
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    database.close_connection()
    database.init_db()
    yield
    database.close_connection()


async def _no_sleep(_seconds: float) -> None:
    return None


def _green(platform: str) -> None:
    """Write a fresh session into the profile path seeded for ``platform``."""
    record = database.get_connection(platform)
    assert record is not None
    write_session(record["profile_path"], f"operator-{platform}")


def _persisted_content_ids(idea_id: str) -> list[str | None]:
    """Read the draft ids stored on every history row, newest first."""
    rows = database.get_pool().execute(
        "SELECT content_id FROM post_history WHERE idea_id = ? ORDER BY id DESC",
        (idea_id,),
    )
    return [row[0] for row in rows]


def _register(monkeypatch, platform: str, handler: type) -> None:
    monkeypatch.setitem(scheduler.HANDLERS, platform, handler)
    monkeypatch.setattr(scheduler.compose.asyncio, "sleep", _no_sleep)


async def test_verified_green_platform_composes_and_records_one_success(
    sqlite_db, monkeypatch
) -> None:
    """A green, verified platform types its draft and records that draft's id."""
    mastodon = recording_handler("mastodon")
    _register(monkeypatch, "mastodon", mastodon)
    _green("mastodon")

    idea_id = database.store_idea("Integration topic", BASE_CONTENT, ["mastodon"])
    assert database.get_ready_ideas() == [], "unapproved idea must not be scheduled"
    approved = database.approve_idea(idea_id, "mastodon")
    assert approved is not None
    assert approved["status"] == READY_TO_POST

    ready = database.get_ready_ideas()
    assert [idea["id"] for idea in ready] == [idea_id]
    await scheduler.process_idea(ready[0])

    draft = database.latest_content(idea_id, "mastodon")
    assert draft is not None
    assert mastodon.calls == [draft["body"]]
    rows = database.get_post_history(idea_id)
    assert [(row["platform"], row["status"]) for row in rows] == [
        ("mastodon", COMPOSED)
    ]
    assert _persisted_content_ids(idea_id) == [draft["id"]]
    after = database.get_idea(idea_id)
    assert after is not None
    assert after["status"] == READY_TO_POST


async def test_unverified_platform_is_never_composed(sqlite_db, monkeypatch) -> None:
    """Only the verified platform is touched; its compose leaves the idea ready."""
    mastodon = recording_handler("mastodon")
    linkedin = recording_handler("linkedin")
    _register(monkeypatch, "mastodon", mastodon)
    _register(monkeypatch, "linkedin", linkedin)
    _green("mastodon")
    _green("linkedin")

    idea_id = database.store_idea(
        "Integration topic", BASE_CONTENT, ["mastodon", "linkedin"]
    )
    database.approve_idea(idea_id, "linkedin")

    await scheduler.process_idea(database.get_ready_ideas()[0])

    assert mastodon.calls == []
    assert len(linkedin.calls) == 1
    assert [row["platform"] for row in database.get_post_history(idea_id)] == [
        "linkedin"
    ]


async def test_profile_missing_records_nothing_and_next_platform_composes(
    sqlite_db, monkeypatch
) -> None:
    """A missing profile skips history; a sibling platform still composes."""
    missing = recording_handler(
        "mastodon", failure=ProfileMissing("no browser profile for mastodon")
    )
    linkedin = recording_handler("linkedin")
    _register(monkeypatch, "mastodon", missing)
    _register(monkeypatch, "linkedin", linkedin)
    _green("mastodon")
    _green("linkedin")

    idea_id = database.store_idea(
        "Integration topic", BASE_CONTENT, ["mastodon", "linkedin"]
    )
    database.approve_idea(idea_id, "mastodon")
    database.approve_idea(idea_id, "linkedin")

    await scheduler.process_idea(database.get_ready_ideas()[0])

    assert len(missing.calls) == 1, "the missing-profile platform was tried"
    assert len(linkedin.calls) == 1, "the next platform still composed"
    rows = database.get_post_history(idea_id)
    assert [(row["platform"], row["status"]) for row in rows] == [
        ("linkedin", COMPOSED)
    ]
    after = database.get_idea(idea_id)
    assert after is not None
    assert after["status"] == READY_TO_POST, "not every verified platform posted"


async def test_composer_failure_records_one_failed_attempt_with_content_id(
    sqlite_db, monkeypatch
) -> None:
    """A crash is one failed row tied to the draft, counted for retry."""
    broken = recording_handler("mastodon", failure=RuntimeError("composer crashed"))
    _register(monkeypatch, "mastodon", broken)
    _green("mastodon")

    idea_id = database.store_idea("Integration topic", BASE_CONTENT, ["mastodon"])
    database.approve_idea(idea_id, "mastodon")

    await scheduler.process_idea(database.get_ready_ideas()[0])

    draft = database.latest_content(idea_id, "mastodon")
    assert draft is not None
    rows = database.get_post_history(idea_id)
    assert len(rows) == 1
    assert rows[0]["status"] == FAILED
    assert rows[0]["error_log"] == "composer crashed"
    assert _persisted_content_ids(idea_id) == [draft["id"]]
    after = database.get_idea(idea_id)
    assert after is not None
    assert after["status"] == READY_TO_POST
    assert after["attempt_count"] == 1


async def test_compose_one_shot_bypasses_verification_but_records_success(
    sqlite_db, monkeypatch
) -> None:
    """The manual one-shot composes unverified platforms and records the draft."""
    mastodon = recording_handler("mastodon")
    _register(monkeypatch, "mastodon", mastodon)
    _green("mastodon")

    idea_id = database.store_idea("Manual topic", BASE_CONTENT, ["mastodon"])
    draft = database.save_content(
        idea_id, "mastodon", "Operator-authored draft.", provider="template", model="v1"
    )

    await run_manual.compose_one_shot(idea_id, ["mastodon"])

    assert mastodon.calls == ["Operator-authored draft."]
    rows = database.get_post_history(idea_id)
    assert [row["status"] for row in rows] == [COMPOSED]
    assert _persisted_content_ids(idea_id) == [draft["id"]]


def test_record_post_is_retained_and_appends_newest_first(sqlite_db) -> None:
    """The direct database recorder still appends one row per attempt, newest first."""
    idea_id = database.store_idea("Integration topic", BASE_CONTENT, ["mastodon"])
    database.approve_idea(idea_id, "mastodon")

    database.record_post(idea_id, "mastodon", True, url="https://example.test/first")
    database.record_post(idea_id, "mastodon", False, error="composer crashed")

    rows = database.get_post_history(idea_id)
    assert [
        (row["platform"], row["status"], row["error_log"], row["published_url"])
        for row in rows
    ] == [
        ("mastodon", FAILED, "composer crashed", None),
        ("mastodon", POSTED, None, "https://example.test/first"),
    ]
