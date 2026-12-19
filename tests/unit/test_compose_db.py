"""Contract tests for the compose readers behind the composer-check rail.

``latest_compose_attempt`` is the rail's only window into ``post_history``: it
must see the newest row that carries a draft, ignore plain posting rows, and
never leak another idea's or platform's attempt. ``async_get_content`` resolves
the draft that row was typed from.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from autonomedia.core.database import (
    async_get_content,
    async_latest_compose_attempt,
    close_connection,
    init_db,
    latest_compose_attempt,
    record_compose,
    save_content,
    store_idea,
)
from autonomedia.core.status import COMPOSED


@pytest.fixture
def db(tmp_path, monkeypatch) -> Iterator[None]:
    """Point the module connection at a throwaway SQLite file."""
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "compose-readers.db"))
    init_db()
    try:
        yield
    finally:
        close_connection()


def _idea(topic: str = "Compose readers") -> str:
    return store_idea(topic, "Base content.", ["mastodon"])


def _attempt(
    idea_id: str,
    platform: str,
    body: str,
    observed: str,
    *,
    with_content: bool = True,
) -> dict[str, Any]:
    draft = save_content(idea_id, platform, body)
    record_compose(
        idea_id,
        platform,
        success=True,
        content_id=draft["id"] if with_content else None,
        observed_text=observed,
    )
    return draft


def test_latest_compose_attempt_scopes_to_the_idea_and_platform(db):
    idea_id = _idea()
    _attempt(idea_id, "mastodon", "First draft.", "First read-back")
    newest = _attempt(idea_id, "mastodon", "Second draft.", "Second read-back")
    _attempt(idea_id, "x", "X draft.", "X read-back")
    _attempt(_idea("Other idea"), "mastodon", "Other draft.", "Other read-back")

    row = latest_compose_attempt(idea_id, "mastodon")

    assert row is not None
    assert row["idea_id"] == idea_id
    assert row["platform"] == "mastodon"
    assert row["status"] == COMPOSED
    assert row["content_id"] == newest["id"]
    assert row["observed_text"] == "Second read-back"
    assert row["error_log"] is None


def test_latest_compose_attempt_ignores_rows_without_a_draft(db):
    idea_id = _idea()
    kept = _attempt(idea_id, "mastodon", "Kept draft.", "Kept read-back")
    record_compose(idea_id, "mastodon", success=False, error="composer never opened")

    row = latest_compose_attempt(idea_id, "mastodon")

    assert row is not None
    assert row["content_id"] == kept["id"]
    assert row["observed_text"] == "Kept read-back"


def test_latest_compose_attempt_is_none_when_no_compose_row_exists(db):
    idea_id = _idea()
    record_compose(idea_id, "mastodon", success=False, error="composer never opened")

    assert latest_compose_attempt(idea_id, "mastodon") is None
    assert latest_compose_attempt("missing-idea", "mastodon") is None


async def test_async_latest_compose_attempt_returns_the_same_row(db):
    idea_id = _idea()
    draft = _attempt(idea_id, "mastodon", "Async draft.", "Async read-back")

    row = await async_latest_compose_attempt(idea_id, "mastodon")

    assert row is not None
    assert row["id"] == latest_compose_attempt(idea_id, "mastodon")["id"]
    assert row["content_id"] == draft["id"]
    assert row["observed_text"] == "Async read-back"


async def test_async_get_content_returns_the_stored_draft(db):
    idea_id = _idea()
    draft = save_content(idea_id, "mastodon", "Stored body.", spec_id="v7")

    row = await async_get_content(draft["id"])

    assert row is not None
    assert row["id"] == draft["id"]
    assert row["idea_id"] == idea_id
    assert row["platform"] == "mastodon"
    assert row["spec_id"] == "v7"
    assert row["body"] == "Stored body."


async def test_async_get_content_is_none_for_a_missing_draft(db):
    assert await async_get_content("missing-content") is None
