"""Use-case: an approved draft in All drafts offers Publish now, behind a confirm.

The E2E server has publishing disabled and no sessions, so the test stops at
the confirmation dialog: cancelling it must send nothing.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e


def test_an_approved_draft_offers_publish_now_behind_a_confirmation(
    page: Page, dashboard_base_url: str
) -> None:
    created = page.request.post(
        f"{dashboard_base_url}/api/ideas",
        data={
            "topic": "Publish now e2e",
            "content": "A body.",
            "platforms": ["bluesky"],
        },
    ).json()
    idea_id = created["idea_id"]
    page.request.post(
        f"{dashboard_base_url}/api/ideas/{idea_id}/platforms/bluesky/draft"
    )
    page.request.post(f"{dashboard_base_url}/api/ideas/{idea_id}/approve-drafts")

    posted: list[str] = []
    page.on(
        "request",
        lambda req: (
            posted.append(req.url)
            if req.method == "POST" and req.url.endswith("/publish")
            else None
        ),
    )
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "All drafts")
    view = page.get_by_role("region", name="All drafts view")
    view.get_by_role("textbox", name="Search").fill("Publish now e2e")
    view.get_by_role("button", name="Apply filters", exact=True).click()
    view.get_by_role("row").filter(has_text="Publish now e2e").first.click()

    button = view.get_by_role(
        "button", name=f"Publish the bluesky draft for {idea_id} now"
    )
    expect(button).to_be_visible()
    button.click()

    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Publish to bluesky now?")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_hidden()
    assert posted == []


def test_a_needs_review_attempt_offers_record_the_real_link(
    page: Page, dashboard_base_url: str
) -> None:
    """The outcome is stubbed (the E2E server never publishes); the page must
    show it, ask for the address, and send it to the attempt's link route."""
    created = page.request.post(
        f"{dashboard_base_url}/api/ideas",
        data={
            "topic": "Record link e2e",
            "content": "A body.",
            "platforms": ["linkedin"],
        },
    ).json()
    idea_id = created["idea_id"]
    page.request.post(
        f"{dashboard_base_url}/api/ideas/{idea_id}/platforms/linkedin/draft"
    )
    page.request.post(f"{dashboard_base_url}/api/ideas/{idea_id}/approve-drafts")

    real = "https://www.linkedin.com/feed/update/urn:li:activity:7539234657041559552/"
    attempt = {
        "id": 41,
        "status": "needs_review",
        "published_url": None,
        "error_log": "Publish was clicked but no post link was observed",
    }
    sent: list[dict] = []

    def status(route) -> None:
        route.fulfill(json={"content_id": "x", "attempt": attempt})

    def link(route) -> None:
        sent.append(route.request.post_data_json)
        attempt.update(status="published", published_url=real)
        route.fulfill(json={"was_status": "needs_review", "url": real})

    page.route("**/api/contents/*/publish", status)
    page.route("**/api/contents/*/attempts/41/link", link)
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "All drafts")
    view = page.get_by_role("region", name="All drafts view")
    view.get_by_role("textbox", name="Search").fill("Record link e2e")
    view.get_by_role("button", name="Apply filters", exact=True).click()
    view.get_by_role("row").filter(has_text="Record link e2e").first.click()

    expect(view.get_by_text("Last publish attempt: needs review")).to_be_visible()
    view.get_by_role(
        "button", name=f"Record the real link of the linkedin post for {idea_id}"
    ).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("textbox").fill(real)
    dialog.get_by_role("button", name="Record link").click()
    expect(dialog).to_contain_text("Link recorded")
    dialog.get_by_role("button", name="OK").click()

    assert sent == [{"url": real}]
    expect(view.get_by_text("Last publish attempt: published")).to_be_visible()
    expect(
        view.get_by_role(
            "button", name=f"Correct the link of the linkedin post for {idea_id}"
        )
    ).to_be_visible()


def test_an_already_published_draft_offers_no_second_publish(
    page: Page, dashboard_base_url: str
) -> None:
    """A repeat is a fresh rewrite: once posted, the row shows why instead of
    a button. The published count is stubbed (the E2E server never publishes)."""
    created = page.request.post(
        f"{dashboard_base_url}/api/ideas",
        data={
            "topic": "Published once e2e",
            "content": "A body.",
            "platforms": ["bluesky"],
        },
    ).json()
    idea_id = created["idea_id"]
    page.request.post(
        f"{dashboard_base_url}/api/ideas/{idea_id}/platforms/bluesky/draft"
    )
    page.request.post(f"{dashboard_base_url}/api/ideas/{idea_id}/approve-drafts")

    def published_once(route) -> None:
        rows = route.fetch().json()
        for row in rows:
            if row["idea_id"] == idea_id:
                row["published_count"] = 1
                row["state"] = "published"
        route.fulfill(json=rows)

    page.route("**/api/contents?*", published_once)
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "All drafts")
    view = page.get_by_role("region", name="All drafts view")
    view.get_by_role("textbox", name="Search").fill("Published once e2e")
    view.get_by_role("button", name="Apply filters", exact=True).click()
    view.get_by_role("row").filter(has_text="Published once e2e").first.click()

    expect(
        view.get_by_text("Published; a repeat needs a fresh rewrite")
    ).to_be_visible()
    expect(
        view.get_by_role("button", name=f"Publish the bluesky draft for {idea_id} now")
    ).to_have_count(0)


def test_a_needs_review_draft_shows_its_state_and_offers_no_publish_now(
    page: Page, dashboard_base_url: str
) -> None:
    """It may already be live: the row shows needs review (plan D1) and only
    the record-link path, never a second Publish now. The state is stubbed."""
    created = page.request.post(
        f"{dashboard_base_url}/api/ideas",
        data={
            "topic": "Needs review e2e",
            "content": "A body.",
            "platforms": ["bluesky"],
        },
    ).json()
    idea_id = created["idea_id"]
    page.request.post(
        f"{dashboard_base_url}/api/ideas/{idea_id}/platforms/bluesky/draft"
    )
    page.request.post(f"{dashboard_base_url}/api/ideas/{idea_id}/approve-drafts")

    def needs_review(route) -> None:
        rows = route.fetch().json()
        for row in rows:
            if row["idea_id"] == idea_id:
                row["state"] = "needs_review"
        route.fulfill(json=rows)

    page.route("**/api/contents?*", needs_review)
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "All drafts")
    view = page.get_by_role("region", name="All drafts view")
    view.get_by_role("textbox", name="Search").fill("Needs review e2e")
    view.get_by_role("button", name="Apply filters", exact=True).click()
    row = view.get_by_role("row").filter(has_text="Needs review e2e").first
    expect(row).to_contain_text("needs review")
    row.click()
    expect(
        view.get_by_role("button", name=f"Publish the bluesky draft for {idea_id} now")
    ).to_have_count(0)
