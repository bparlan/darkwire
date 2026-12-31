"""Use-case: a new operator says where they are, and puts a connection to use.

Nothing is switched on by connecting; each change is the operator's own click.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.use_cases.nav import open_view

pytestmark = pytest.mark.e2e


@pytest.fixture
def base(page: Page, dashboard_base_url: str) -> Iterator[str]:
    """The dashboard; what these tests switch is put back for the others."""
    yield dashboard_base_url
    api = f"{dashboard_base_url}/api"
    page.request.delete(f"{api}/settings/timezone")
    page.request.delete(f"{api}/settings/api_platforms")
    page.request.delete(f"{api}/settings/publishable_platforms")


def _setting(page: Page, base: str, key: str) -> object:
    rows = page.request.get(f"{base}/api/settings").json()["settings"]
    return next(row["value"] for row in rows if row["key"] == key)


@pytest.mark.browser_context_args(timezone_id="Europe/Athens")
def test_the_timezone_is_asked_once(page: Page, base: str) -> None:
    page.goto(base)
    needs = page.locator("#today-needs")
    expect(needs).to_contain_text("Which timezone are you in?")
    needs.get_by_role("button", name="Use Europe/Athens").click()
    expect(needs).not_to_contain_text("timezone")
    assert _setting(page, base, "timezone") == "Europe/Athens"

    page.get_by_role("button", name="Undo").click()
    expect(needs).to_contain_text("Which timezone are you in?")
    needs.get_by_role("button", name="Another one").click()
    expect(page.locator('[data-setting="timezone"]')).to_be_visible()


def test_connecting_switches_nothing_on_until_the_click(page: Page, base: str) -> None:
    start = {
        "flow_id": "f1",
        "platform": "bluesky",
        "step": "open_url",
        "url": "https://example.com/authorize",
        "note": "",
    }
    done = {"platform": "bluesky", "connected": True, "detail": "Connected as @me."}
    sent: list[str] = []

    def checked(route: Route) -> None:
        sent.append("check")
        row = {"platform": "bluesky", "label": "Bluesky", "status": "green"}
        route.fulfill(json={**row, "handle": "@me", "state_reason": "live"})

    page.route("**/api/connect/start", lambda route: route.fulfill(json=start))
    page.route("**/api/connect/finish", lambda route: route.fulfill(json=done))
    page.route("**/api/connections/bluesky/refresh", checked)
    page.goto(base)
    open_view(page, "Platforms")
    page.get_by_role("button", name="Connect Bluesky").click()
    dialog = page.get_by_role("dialog", name="Connect Bluesky")
    dialog.get_by_label("Your Bluesky handle").fill("me.example")
    dialog.get_by_role("button", name="Continue").click()
    dialog.get_by_label("Code shown after you authorize").fill("code")
    dialog.get_by_role("button", name="Connect", exact=True).click()

    expect(dialog).to_contain_text("Connected as @me.")
    use = dialog.get_by_role("button", name="Post here: Bluesky")
    expect(use).to_be_visible()
    expect(dialog).to_contain_text("Nothing is posted by this")
    assert "bluesky" not in _setting(page, base, "api_platforms")
    assert "bluesky" not in _setting(page, base, "publishable_platforms")

    use.click()
    expect(dialog).to_contain_text("Bluesky is on as @me")
    assert sent == ["check"]
    assert "bluesky" in _setting(page, base, "api_platforms")
    assert "bluesky" in _setting(page, base, "publishable_platforms")
    assert _setting(page, base, "publish_enabled") is False
    assert _setting(page, base, "scheduler_mode") == "off"


def test_the_browser_way_has_a_name_of_its_own(page: Page, base: str) -> None:
    page.goto(base)
    open_view(page, "Platforms")
    card = page.locator('.platform-card[data-platform="mastodon"]')
    expect(card.get_by_role("button", name="Connect Mastodon")).to_be_visible()
    expect(card.get_by_role("button", name="Browser sign-in Mastodon")).to_be_visible()
    linkedin = page.locator('.platform-card[data-platform="linkedin"]')
    expect(linkedin.get_by_role("button", name="Browser sign-in")).to_have_count(0)
