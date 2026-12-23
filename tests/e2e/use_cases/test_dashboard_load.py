"""Use-case: dashboard loads with runtime status integrated into the rail.

Catches regressions in: route serving (HTML at /), static JS mount,
/api/health wiring, and the status values the design shell exposes.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import menu, open_view

pytestmark = pytest.mark.e2e


def test_dashboard_loads_with_rail_status(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")

    expect(page).to_have_title("Darkwire")
    expect(page.get_by_role("heading", name=re.compile(r"Darkwire$"))).to_be_visible()

    expect(menu(page)).to_be_visible()

    version = page.get_by_role("status", name="Version")
    expect(version).to_have_text(re.compile(r"^v\d+\.\d+\.\d+$"))
    expect(page.locator(".rail-credit")).to_contain_text("developed by @bparlan")

    for name in ("Today", "Library", "Calendar", "Inbox", "Setup"):
        expect(menu(page).get_by_role("button", name=name, exact=True)).to_be_visible()
    number = re.compile(r"^(?:\d+|—)$")
    expect(menu(page).locator("#status-today")).to_have_text(number)
    expect(menu(page).locator("#status-inbox")).to_have_text(number)

    tabs = page.get_by_role("navigation", name="Page tabs")
    expect(tabs.locator("#status-reviewq")).to_have_text(number)
    open_view(page, "Ideas")
    expect(tabs.locator("#status-review")).to_have_text(number)
    expect(tabs.locator("#status-approved")).to_have_text(number)
    open_view(page, "Scheduler")
    expect(tabs.locator("#status-mode")).to_have_text(
        re.compile(r"^(?:OFF|REHEARSAL|LIVE)$")
    )
    expect(tabs.locator("#status-publish")).to_have_text(re.compile(r"^(?:ON|OFF)$"))
    open_view(page, "Platforms")
    expect(tabs.locator("#status-sessions")).to_have_text(
        re.compile(r"^(?:\d+/\d+|—)$")
    )

    expect(page.get_by_role("region", name="Runtime status")).to_have_count(0)
