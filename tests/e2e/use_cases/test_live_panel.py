"""Use-case: the left panel shows the runtime's live state from /api/rail.

The E2E server is a plain uvicorn app with no scheduler loop, so the panel
must say the loop has not started rather than pretend it runs.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, Route, expect

pytestmark = pytest.mark.e2e

PLATFORMS = (
    "Mastodon",
    "LinkedIn",
    "X (Twitter)",
    "Threads",
    "Bluesky",
    "Facebook Pages",
    "Farcaster",
    "Nostr",
    "Lens",
)


def test_live_panel_shows_the_runtime(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")
    panel = page.get_by_role("region", name="Live status")
    expect(panel).to_be_visible()

    expect(panel.get_by_test_id("live-mode")).to_have_text(
        re.compile(r"(OFF|REHEARSAL|LIVE)")
    )
    expect(panel.get_by_test_id("live-scheduler")).to_have_text(
        "The scheduler has not started"
    )

    signals = panel.get_by_role("list", name="Platform signals")
    expect(signals.get_by_role("listitem")).to_have_count(len(PLATFORMS))
    for label in PLATFORMS:
        item = signals.get_by_role("listitem").filter(has_text=label)
        expect(item).to_have_count(1)
        expect(item).to_have_attribute(
            "data-signal", re.compile(r"^(green|amber|red|grey)$")
        )
        expect(item.get_by_role("button")).to_have_count(1)
        expect(item).to_contain_text(re.compile(r"\d+/\d+|\d+/—|off"))

    for name in ("Needs you", "Next posts"):
        rows = panel.get_by_role("list", name=name).get_by_role("listitem")
        expect(rows.first).to_be_visible()
    expect(panel.get_by_test_id("live-updated")).to_have_text(
        re.compile(r"^Updated \d{2}:\d{2}")
    )


def test_a_refresh_during_a_poll_still_shows_the_new_state(
    page: Page, dashboard_base_url: str
) -> None:
    """A refresh asked for while a poll is on the wire must not reuse that poll.

    The poll was read before the halt; the rail must fetch once more after it.
    The page's fetch holds one rail response back so the race is certain.
    """
    page.goto(f"{dashboard_base_url}/")
    panel = page.get_by_role("region", name="Live status")
    expect(panel.get_by_test_id("live-scheduler")).to_be_visible()
    # The page's own first poll must be over, or it is the one in flight.
    expect(page.locator("#live-updated")).to_contain_text("Updated")
    page.evaluate(
        """() => {
            const real = window.fetch;
            let held = false;
            window.fetch = async (url, options) => {
                const response = await real(url, options);
                if (!held && String(url).includes('/api/rail')) {
                    held = true;
                    await new Promise((resolve) => setTimeout(resolve, 800));
                }
                return response;
            };
            window.autonomediaRail.refresh();  // read before the halt, held back
        }"""
    )
    page.wait_for_timeout(200)  # that response is now read and held
    page.request.post(
        f"{dashboard_base_url}/api/schedule/halt", data={"reason": "e2e held poll"}
    )
    try:
        page.evaluate("window.autonomediaRail.refresh()")
        expect(panel.get_by_test_id("live-halt")).to_have_text(
            re.compile("e2e held poll")
        )
    finally:
        page.request.post(f"{dashboard_base_url}/api/schedule/clear-halt")


def test_live_panel_refreshes_after_a_halt(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")
    panel = page.get_by_role("region", name="Live status")
    expect(panel.get_by_test_id("live-scheduler")).to_be_visible()

    page.request.post(
        f"{dashboard_base_url}/api/schedule/halt", data={"reason": "e2e halt check"}
    )
    try:
        page.evaluate("window.autonomediaRail.refresh()")
        expect(panel.get_by_test_id("live-halt")).to_have_text(
            re.compile("e2e halt check")
        )
        expect(
            panel.get_by_role("list", name="Needs you").get_by_role("listitem").first
        ).to_contain_text(re.compile("halt", re.I))
        # P5.5: a card opens the page that fixes it.
        panel.get_by_role("button", name=re.compile("Publishing halted")).click()
        expect(page.get_by_role("region", name="Scheduler view")).to_be_visible()
    finally:
        page.request.post(f"{dashboard_base_url}/api/schedule/clear-halt")


def test_a_platform_halt_shows_everywhere_and_clears_alone(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    panel = page.get_by_role("region", name="Live status")
    expect(panel.get_by_test_id("live-scheduler")).to_be_visible()

    page.request.post(
        f"{dashboard_base_url}/api/schedule/halt",
        data={"reason": "e2e signed out", "platform": "bluesky"},
    )
    try:
        page.evaluate("window.autonomediaRail.refresh()")
        expect(panel.get_by_test_id("live-halt")).to_have_text(
            re.compile("bluesky halted: e2e signed out")
        )
        banner = page.get_by_role("alert", name="Halted platforms")
        expect(banner).to_contain_text("bluesky: e2e signed out")
        expect(
            page.get_by_role("alert").filter(has_text="Scheduler halted:")
        ).to_be_hidden()

        banner.get_by_role("button", name="Clear bluesky halt").click()
        expect(banner).to_be_hidden()
        expect(panel.get_by_test_id("live-halt")).to_be_hidden()
    finally:
        page.request.post(
            f"{dashboard_base_url}/api/schedule/clear-halt",
            data={"platform": "bluesky"},
        )


def test_a_platform_icon_opens_its_card(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")
    signals = page.get_by_role("list", name="Platform signals")
    signals.get_by_role("button", name=re.compile("Nostr")).click()
    view = page.get_by_role("region", name="Platforms view")
    expect(view.locator('.platform-card[data-platform="nostr"]')).to_be_in_viewport()


def test_a_locked_panel_says_why_the_platforms_are_grey(
    page: Page, dashboard_base_url: str
) -> None:
    """0.57.2: grey for all looked as if the connections were gone."""

    def connect_one(route: Route) -> None:
        payload = route.fetch().json()
        payload.update(publish_enabled=False)
        payload["mode"]["value"] = "live"
        for row in payload["platforms"]:
            row.update(signal="grey", session="green", reason="turned off")
        payload["platforms"][0]["reason"] = "connected, publishing is locked"
        route.fulfill(json=payload)

    page.route("**/api/rail", connect_one)
    page.goto(f"{dashboard_base_url}/")
    expect(page.get_by_test_id("live-locked")).to_have_text(
        "1 of 1 turned on are connected. Grey because publishing is locked."
    )
    tile = page.get_by_role("list", name="Platform signals").get_by_role("listitem")
    expect(tile.first).to_contain_text("not posting, connected, publishing is locked")
    expect(tile.nth(1).locator(".live-usage")).to_have_text("off")
    # The chosen mode alone read as if posts went out.
    expect(page.get_by_test_id("live-mode")).to_contain_text("LIVE, BUT LOCKED")
