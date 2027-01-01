"""Use-case: turn a platform on or off from its card, and read the ideas legend."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e


def test_a_platform_is_turned_on_after_a_confirmation_and_off_at_once(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Platforms")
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
    page.goto(f"{dashboard_base_url}/#ideas")
    page.get_by_role("button", name="About Ideas").click()
    legend = page.get_by_role("list", name="What the platform marks mean")
    for text in (
        "approved draft",
        "draft to review",
        "text not in use",
        "no draft yet",
        "not targeted",
    ):
        expect(legend).to_contain_text(text)
    expect(legend.locator(".platform-mark svg.platform-icon")).to_have_count(5)


def test_a_cards_own_settings_are_saved_at_once_and_undone(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Platforms")

    def stored() -> dict:
        rows = page.request.get(f"{dashboard_base_url}/api/connections").json()
        return next(r for r in rows if r["platform"] == "bluesky")["settings"]

    before = stored()
    limit = page.get_by_label("Bluesky: Posts a day")
    limit.fill("2")
    limit.press("Tab")
    note = page.locator("#undo-text")
    expect(note).to_have_text("Bluesky: posts a day changed")
    assert stored()["daily_limit"] == 2
    page.locator("#undo-button").click()
    expect(limit).to_have_value(str(before["daily_limit"]))

    # Another way to post redraws the card; what is typed elsewhere stays.
    notes = page.get_by_label("Mastodon: Notes for the model")
    notes.fill("Half a sen")
    route = page.get_by_label("Bluesky: Posts through")
    page.route("**/api/connections/mastodon/settings", lambda r: r.abort())
    route.focus()
    route.select_option("api")
    card = page.locator('.platform-card[data-platform="bluesky"]')
    expect(card).to_contain_text("posts through the official API")
    expect(notes).to_have_value("Half a sen")
    expect(route).to_be_focused()
    page.locator("#undo-button").click()
    expect(route).to_have_value("browser")
    assert stored() == before

    # One way to post: nothing to choose. A bad number is explained.
    expect(page.get_by_label("Nostr: Posts through")).to_have_count(0)
    limit.fill("")
    limit.press("Tab")
    expect(card.get_by_role("alert")).to_contain_text("whole number")
