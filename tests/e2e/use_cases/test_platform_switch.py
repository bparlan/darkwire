"""Use-case: turn a platform on or off from its card, and read the ideas legend."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_a_platform_is_turned_on_after_a_confirmation_and_off_at_once(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Platforms", exact=True
    ).click()
    lens = page.get_by_role("checkbox", name="Lens on")
    expect(lens).not_to_be_checked()

    lens.click()
    question = page.get_by_role("dialog", name="Turn Lens on?")
    question.get_by_role("button", name="Cancel").click()
    expect(lens).not_to_be_checked()

    lens.click()
    with page.expect_response("**/api/connections/lens/switch"):
        question.get_by_role("button", name="Turn on").click()
    expect(lens).to_be_checked()
    assert "lens" in _publishable(page, dashboard_base_url)

    with page.expect_response("**/api/connections/lens/switch"):
        lens.click()  # off needs no question
    expect(page.locator('.platform-card--off[data-platform="lens"]')).to_be_visible()
    assert "lens" not in _publishable(page, dashboard_base_url)


def _publishable(page: Page, base_url: str) -> list[str]:
    rows = page.request.get(f"{base_url}/api/settings").json()["settings"]
    return next(r["value"] for r in rows if r["key"] == "publishable_platforms")


def test_the_ideas_legend_shows_a_real_mark_per_state(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    legend = page.get_by_role("list", name="What the platform marks mean")
    for text in ("approved draft", "draft to review", "no draft yet", "not targeted"):
        expect(legend).to_contain_text(text)
    expect(legend.locator(".platform-mark svg.platform-icon")).to_have_count(4)
