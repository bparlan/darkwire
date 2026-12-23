"""Use-case: create an idea in the full form; its first drafts write themselves.

The cross-feature journey: New idea -> More -> POST /api/ideas -> the idea's page
opens -> POST /api/ideas/{id}/write -> the background job stores one draft per
platform -> the page shows them. A break in any link fails here.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_create_idea_then_preview_rewrites(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/#ideas")
    page.get_by_role("button", name="New idea", exact=True).click()

    create_region = page.get_by_role("region", name="Create idea form")
    expect(create_region).to_be_visible()
    create_region.get_by_role("button", name="More…").click()
    create_region.get_by_label("Topic", exact=True).fill("E2E Launch Topic")
    create_region.get_by_label("Content", exact=True).fill(
        "Shipping a new dashboard for creators."
    )
    create_region.get_by_role("checkbox", name="Mastodon", exact=True).check()

    with page.expect_response("**/api/ideas") as response_info:
        create_region.get_by_role("button", name="Create Idea button").click()
    assert response_info.value.ok
    created = response_info.value.json()
    assert created["status"] == "pending_rewrite"
    idea_id = created["idea_id"]

    expect(create_region).to_be_hidden()
    expect(page.get_by_role("heading", name="Base content")).to_be_visible()
    expect(page.get_by_text("E2E Launch Topic", exact=True).first).to_be_visible()

    detail = page.locator(f"#idea-detail-{idea_id}")
    expect(detail).to_be_visible()
    page.get_by_role("button", name="Drafts of E2E Launch Topic").click()
    expect(detail.get_by_role("heading", name="Drafts (1)")).to_be_visible()
    expect(detail.locator(".content-card h5")).to_contain_text("Mastodon")
    expect(page.get_by_role("log", name="Preview Output")).to_have_count(0)
