"""Use-case: each platform card shows its supervised first-post checklist."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e


def test_platform_cards_show_the_first_post_checklist(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Platforms")

    checklist = page.get_by_role("list", name="Bluesky first post checklist")
    expect(checklist).to_be_visible()
    expect(checklist.get_by_role("listitem")).to_have_count(6)
    expect(checklist.get_by_role("listitem").first).to_contain_text("Connected")
    expect(checklist.get_by_role("listitem").last).to_contain_text("You confirmed it")
    # Nothing was published on the E2E server, so nothing can be confirmed.
    expect(page.get_by_role("button", name="Confirm Bluesky first post")).to_have_count(
        0
    )
