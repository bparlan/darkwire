"""Publish preflight and transaction tests for the content-based model.

Publishing is the one irreversible action. ``check_publish_ready`` must reject
every unsafe content row with the right 4xx before a browser opens, and the
claim/attempt helpers must allow exactly one in-flight attempt per content.
"""

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from autonomedia.browser.session import write_session
from autonomedia.core.config import settings
from autonomedia.core.database import (
    approve_content,
    claim_content_for_publish,
    close_connection,
    finish_publish_attempt,
    get_content,
    get_idea,
    get_pool,
    get_post_history,
    init_db,
    pause_content,
    pause_idea,
    save_content,
    store_idea,
)
from autonomedia.core.status import ATTEMPTING, NEEDS_REVIEW, PUBLISHED
from autonomedia.publish import (
    PublishConflict,
    PublishDisabled,
    PublishNotFound,
    PublishRateLimited,
    check_publish_ready,
    is_permalink,
)


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Run every query against a throwaway database and profile directory."""
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "publish.db"))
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


def make_ready_content(
    *,
    idea_platforms: tuple[str, ...] = ("mastodon",),
    platform: str = "mastodon",
    draft: str | None = "Draft body.",
    green: bool = True,
) -> tuple[str, str]:
    """Store one idea with an approved latest draft; return idea and content ids."""
    idea_id = store_idea("topic", "Base content.", list(idea_platforms))
    if green:
        write_session(settings.profile_dir("mastodon"), "@operator")
    content_id = ""
    if draft is not None:
        content_id = save_content(idea_id, platform, draft)["id"]
        approve_content(content_id)
    return idea_id, content_id


# --- Preflight gates --------------------------------------------------------


@pytest.mark.parametrize("value", [None, "false", "0"])
def test_disabled_kill_switch_rejects_an_approved_content(
    db, monkeypatch, value: str | None
) -> None:
    _idea_id, content_id = make_ready_content()
    if value is None:
        monkeypatch.delenv("PUBLISH_ENABLED", raising=False)
    else:
        monkeypatch.setenv("PUBLISH_ENABLED", value)

    with pytest.raises(PublishDisabled) as exc:
        check_publish_ready(content_id)

    assert exc.value.status_code == 409


def test_missing_content_is_not_found(db) -> None:
    with pytest.raises(PublishNotFound) as exc:
        check_publish_ready("does-not-exist")

    assert exc.value.status_code == 404


def test_unapproved_content_is_a_conflict(db) -> None:
    idea_id = store_idea("topic", "Base content.", ["mastodon"])
    write_session(settings.profile_dir("mastodon"), "@operator")
    content_id = save_content(idea_id, "mastodon", "Draft body.")["id"]

    with pytest.raises(PublishConflict, match="not approved"):
        check_publish_ready(content_id)


def test_paused_content_is_a_conflict(db) -> None:
    _idea_id, content_id = make_ready_content()
    pause_content(content_id)

    with pytest.raises(PublishConflict, match="content is paused"):
        check_publish_ready(content_id)


def test_paused_idea_is_a_conflict(db) -> None:
    idea_id, content_id = make_ready_content()
    pause_idea(idea_id)

    with pytest.raises(PublishConflict, match="idea is paused"):
        check_publish_ready(content_id)


def test_empty_draft_is_a_conflict(db) -> None:
    _idea_id, content_id = make_ready_content(draft="   \n\t  ")

    with pytest.raises(PublishConflict, match="empty"):
        check_publish_ready(content_id)


def test_platform_without_a_publish_handler_is_a_conflict(db) -> None:
    _idea_id, content_id = make_ready_content(
        idea_platforms=("tiktok",), platform="tiktok", draft="Draft body."
    )

    with pytest.raises(PublishConflict, match="not implemented"):
        check_publish_ready(content_id)


def test_platform_excluded_by_configuration_is_a_conflict(db, monkeypatch) -> None:
    _idea_id, content_id = make_ready_content()
    monkeypatch.setenv("PUBLISH_PLATFORMS", "linkedin")

    with pytest.raises(PublishConflict, match="PUBLISH_PLATFORMS"):
        check_publish_ready(content_id)


@pytest.mark.parametrize(
    ("platform", "url"),
    [
        ("mastodon", "https://m.example/@operator/123"),
        ("mastodon", "https://m.example/web/@operator/123"),
        ("x", "https://x.com/operator/status/1234567890"),
        ("bluesky", "https://bsky.app/profile/operator.bsky.social/post/3kabc"),
        ("threads", "https://www.threads.net/@operator/post/C1abc_-2"),
        (
            "linkedin",
            "https://www.linkedin.com/feed/update/urn:li:share:7000000000000000000",
        ),
        ("facebook_pages", "https://www.facebook.com/example/posts/123"),
        (
            "facebook_pages",
            "https://www.facebook.com/permalink.php?story_fbid=123&id=456",
        ),
    ],
)
def test_each_platform_recognizes_its_permalink(platform, url) -> None:
    assert is_permalink(platform, url)


@pytest.mark.parametrize(
    ("platform", "url"),
    [
        ("mastodon", "https://m.example/explore"),
        ("x", "https://x.com/operator"),
        ("bluesky", "https://bsky.app/profile/operator.bsky.social"),
        ("threads", "https://www.threads.net/@operator"),
        ("linkedin", "https://www.linkedin.com/feed/"),
        ("facebook_pages", "https://www.facebook.com/example"),
        ("tiktok", "https://www.tiktok.com/@operator/video/123"),
    ],
)
def test_a_profile_url_is_not_a_permalink(platform, url) -> None:
    assert not is_permalink(platform, url)


def test_disconnected_session_is_a_conflict(db) -> None:
    _idea_id, content_id = make_ready_content(green=False)

    with pytest.raises(PublishConflict, match="not connected"):
        check_publish_ready(content_id)


def test_recent_publish_inside_the_rate_window_is_rate_limited(db, monkeypatch) -> None:
    monkeypatch.setenv("PUBLISH_MIN_INTERVAL_SECONDS", "60")
    idea_id, content_id = make_ready_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, PUBLISHED, url="https://m/@o/1")

    with pytest.raises(PublishRateLimited, match="minimum gap|rate limited"):
        check_publish_ready(content_id, repost=True)


def test_publish_older_than_the_rate_window_passes(db, monkeypatch) -> None:
    idea_id, content_id = make_ready_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, PUBLISHED, url="https://m/@o/1")
    old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    conn = get_pool()
    conn.execute(
        "UPDATE post_history SET last_posted_at = ? WHERE id = ?", (old, attempt_id)
    )
    conn.commit()
    monkeypatch.setenv("PUBLISH_MIN_INTERVAL_SECONDS", "60")

    content, idea = check_publish_ready(content_id, repost=True)

    assert content["id"] == content_id
    assert idea["id"] == idea_id


def test_an_already_published_content_is_refused_without_repost(db) -> None:
    _idea_id, content_id = make_ready_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, PUBLISHED, url="https://m/@o/1")

    with pytest.raises(PublishConflict, match="already published") as refused:
        check_publish_ready(content_id)

    assert "https://m/@o/1" in str(refused.value)
    assert f"publish --repost {content_id}" in str(refused.value)
    content, _idea = check_publish_ready(content_id, repost=True)
    assert content["id"] == content_id


def test_a_failed_or_needs_review_attempt_does_not_count_as_published(db) -> None:
    _idea_id, content_id = make_ready_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, NEEDS_REVIEW, error="unproven")

    content, _idea = check_publish_ready(content_id)

    assert content["id"] == content_id


async def test_run_publish_refuses_a_spent_variant_for_every_trigger(db) -> None:
    """D3 (P3.3): a published variant is spent; the scheduler cannot repost it
    either. Only the CLI's --repost forces the same text again."""
    from autonomedia.publish import run as publish_module

    _idea_id, content_id = make_ready_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, PUBLISHED, url="https://m/@o/1")

    for trigger in ("manual", "scheduler", "cli"):
        result = await publish_module.run_publish(content_id, trigger)
        assert result["outcome"] == "rejected"
        assert "already published" in result["error"]


def test_editing_a_stored_draft_revokes_its_approval(db) -> None:
    idea_id, _content_id = make_ready_content()
    edited = save_content(idea_id, "mastodon", "Operator-edited final body.")

    with pytest.raises(PublishConflict, match="not approved"):
        check_publish_ready(edited["id"])

    approve_content(edited["id"])
    content, _idea = check_publish_ready(edited["id"])
    assert content["body"] == "Operator-edited final body."


# --- Publish transaction helpers -------------------------------------------


def test_claim_appends_one_attempting_row_and_blocks_a_second(db) -> None:
    idea_id, content_id = make_ready_content()

    attempt_id = claim_content_for_publish(content_id)

    assert attempt_id is not None
    history = get_post_history(idea_id)
    assert len(history) == 1
    assert history[0]["status"] == ATTEMPTING
    assert history[0]["content_id"] == content_id
    assert claim_content_for_publish(content_id) is None


def test_claim_requires_approval(db) -> None:
    idea_id = store_idea("topic", "Base content.", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft body.")["id"]

    assert claim_content_for_publish(content_id) is None
    assert get_post_history(idea_id) == []


def test_claim_rejects_paused_content(db) -> None:
    idea_id, content_id = make_ready_content()
    pause_content(content_id)

    assert claim_content_for_publish(content_id) is None
    assert get_post_history(idea_id) == []


def test_finish_as_needs_review_records_the_error_and_halts(db) -> None:
    idea_id, content_id = make_ready_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None

    finish_publish_attempt(attempt_id, content_id, NEEDS_REVIEW, error="ambiguous")

    rows = get_post_history(idea_id)
    assert rows
    assert rows[0]["status"] == NEEDS_REVIEW
    assert rows[0]["error_log"] == "ambiguous"
    content = get_content(content_id)
    assert content is not None and content["approved_at"] is not None


def test_finish_as_published_records_the_url_without_closing_the_idea(db) -> None:
    idea_id, content_id = make_ready_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None

    finish_publish_attempt(
        attempt_id,
        content_id,
        PUBLISHED,
        url="http://localhost/@operator/42",
        observed_text="Draft body.",
        evidence_path="/tmp/evidence.png",
    )

    rows = get_post_history(idea_id)
    assert rows
    assert rows[0]["status"] == PUBLISHED
    assert rows[0]["published_url"] == "http://localhost/@operator/42"
    assert rows[0]["last_posted_at"] is not None
    idea = get_idea(idea_id)
    assert idea is not None and idea["status"] == "ready_to_post"


def test_partial_index_rejects_a_second_in_flight_attempt(db) -> None:
    _idea_id, content_id = make_ready_content()
    assert claim_content_for_publish(content_id) is not None

    conn = get_pool()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO post_history (idea_id, platform, status, content_id) "
            "SELECT idea_id, platform, ?, id FROM contents WHERE id = ?",
            (ATTEMPTING, content_id),
        )


def test_init_db_is_idempotent_with_existing_published_rows(db) -> None:
    idea_id, content_id = make_ready_content()
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(
        attempt_id, content_id, PUBLISHED, url="http://localhost/@operator/42"
    )

    init_db()

    history = get_post_history(idea_id)
    assert len(history) == 1
    assert history[0]["status"] == PUBLISHED
