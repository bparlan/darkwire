"""Recording a post's real link by hand, after the operator found the post.

Live, Dec 2026: LinkedIn recorded the wrong post's link and a Facebook Page
post went out but ended ``needs_review``. The operator copies the real address
in; the attempt becomes ``published`` with it, nothing else is touched.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from autonomedia.core import first_post
from autonomedia.core.database import (
    FAILED,
    approve_content,
    claim_content_for_publish,
    close_connection,
    finish_publish_attempt,
    get_pool,
    get_post_history,
    init_db,
    platform_halts,
    save_content,
    store_idea,
)
from autonomedia.core.status import NEEDS_REVIEW, PUBLISHED
from autonomedia.publish import (
    PublishConflict,
    PublishInvalid,
    PublishNotFound,
    record_link,
)
from autonomedia.web.main import app

LINKEDIN_POST = (
    "https://www.linkedin.com/feed/update/urn:li:activity:7539234657041559552/"
)
FACEBOOK_POST = "https://www.facebook.com/parlanart/posts/pfbid037YqLR5VeGRpRC1Wv"


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "links.db"))
    init_db()
    try:
        yield
    finally:
        close_connection()


def attempt(platform: str, status: str, url: str | None = None) -> tuple[str, str, int]:
    idea_id = store_idea("topic", "Base content.", [platform])
    content_id = save_content(idea_id, platform, "Draft body.")["id"]
    approve_content(content_id)
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, status, url=url, error="unproven")
    return idea_id, content_id, attempt_id


def events(kind: str) -> list[dict]:
    rows = (
        get_pool()
        .execute("SELECT attempt_id, data FROM events WHERE kind = ?", (kind,))
        .fetchall()
    )
    return [{"attempt_id": r["attempt_id"], **json.loads(r["data"])} for r in rows]


def test_a_needs_review_attempt_becomes_published_with_the_real_link(db):
    idea_id, content_id, attempt_id = attempt("facebook_pages", NEEDS_REVIEW)
    (before,) = get_post_history(idea_id)

    result = record_link(content_id, attempt_id, f"  {FACEBOOK_POST}  ")

    assert (result["status"], result["was_status"]) == (PUBLISHED, NEEDS_REVIEW)
    (row,) = get_post_history(idea_id)
    assert (row["status"], row["published_url"]) == (PUBLISHED, FACEBOOK_POST)
    # Paced from when it went out, not from when the link was typed in, and
    # stored as ISO-8601 like every other publish time (audit v2.0 D1).
    created = datetime.fromisoformat(before["created_at"]).replace(tzinfo=UTC)
    assert row["last_posted_at"] == created.isoformat()
    (event,) = events("publish.link_recorded")
    assert event == {
        "attempt_id": attempt_id,
        "url": FACEBOOK_POST,
        "was_status": NEEDS_REVIEW,
        "was_url": None,
    }
    # The halt stays: clearing it is the operator's own step.
    assert "facebook_pages" in platform_halts()


def test_a_wrong_link_on_a_published_attempt_is_corrected(db):
    wrong = "https://www.linkedin.com/feed/update/urn:li:activity:7534568059353784320/"
    idea_id, content_id, attempt_id = attempt("linkedin", PUBLISHED, url=wrong)
    (before,) = get_post_history(idea_id)

    record_link(content_id, attempt_id, LINKEDIN_POST)

    (row,) = get_post_history(idea_id)
    assert row["published_url"] == LINKEDIN_POST
    assert row["last_posted_at"] == before["last_posted_at"]
    (event,) = events("publish.link_recorded")
    assert (event["was_status"], event["was_url"]) == (PUBLISHED, wrong)
    steps = {step["key"]: step for step in first_post.checklist("linkedin")["steps"]}
    assert steps["published"]["evidence"] == LINKEDIN_POST  # what Confirm will use


@pytest.mark.parametrize(
    "url",
    [
        "https://www.facebook.com/parlanart/posts/pfbid037",  # another platform
        "https://www.linkedin.com/in/bparlan/",  # a profile, not a post
        "https://evil.example/feed/update/urn:li:activity:1/",  # another site
        "javascript:alert(1)",
        "",
    ],
)
def test_anything_but_a_post_link_on_the_platform_is_refused(db, url):
    idea_id, content_id, attempt_id = attempt("linkedin", NEEDS_REVIEW)

    with pytest.raises(PublishInvalid):
        record_link(content_id, attempt_id, url)

    (row,) = get_post_history(idea_id)
    assert (row["status"], row["published_url"]) == (NEEDS_REVIEW, None)
    assert events("publish.link_recorded") == []


def test_an_attempt_that_clicked_nothing_has_no_post_to_link(db):
    _idea_id, content_id, attempt_id = attempt("linkedin", FAILED)

    with pytest.raises(PublishConflict, match="nothing was published"):
        record_link(content_id, attempt_id, LINKEDIN_POST)


def test_the_attempt_must_belong_to_the_content(db):
    _a, content_id, _attempt = attempt("linkedin", NEEDS_REVIEW)
    _b, _other, other_attempt = attempt("linkedin", NEEDS_REVIEW)

    with pytest.raises(PublishConflict):
        record_link(content_id, other_attempt, LINKEDIN_POST)
    with pytest.raises(PublishNotFound):
        record_link("no-such-content", other_attempt, LINKEDIN_POST)


def test_the_api_records_the_link_and_explains_a_refusal(db):
    _idea_id, content_id, attempt_id = attempt("linkedin", NEEDS_REVIEW)
    client = TestClient(app)
    path = f"/api/contents/{content_id}/attempts/{attempt_id}/link"

    refused = client.post(path, json={"url": "https://www.linkedin.com/in/me/"})
    assert refused.status_code == 422
    assert "one linkedin post" in refused.json()["detail"]

    recorded = client.post(path, json={"url": LINKEDIN_POST})
    assert recorded.status_code == 200
    assert recorded.json()["url"] == LINKEDIN_POST
    latest = client.get(f"/api/contents/{content_id}/publish").json()["attempt"]
    assert (latest["status"], latest["published_url"]) == (PUBLISHED, LINKEDIN_POST)


def test_the_cli_records_the_link_and_exits_with_the_reason_on_refusal(
    db, capsys, monkeypatch
):
    from autonomedia.cli import main as cli_main
    from autonomedia.cli.main import main

    # main() reads the operator's .env into the environment; keep it out.
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)

    _idea_id, content_id, attempt_id = attempt("linkedin", NEEDS_REVIEW)

    with pytest.raises(SystemExit, match="one linkedin post"):
        main(["record-link", content_id, str(attempt_id), "https://www.linkedin.com/"])
    main(["record-link", content_id, str(attempt_id), LINKEDIN_POST])

    out = capsys.readouterr().out
    assert LINKEDIN_POST in out and "was: needs_review" in out
