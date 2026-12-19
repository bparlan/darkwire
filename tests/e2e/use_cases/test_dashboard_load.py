"""Use-case: dashboard loads with runtime status integrated into the rail.

Catches regressions in: route serving (HTML at /), static JS mount,
/api/health wiring, and the status values the design shell exposes.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_dashboard_loads_with_rail_status(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")

    expect(page).to_have_title("Darkwire")
    expect(page.get_by_role("heading", name=re.compile(r"Darkwire$"))).to_be_visible()

    nav = page.get_by_role("navigation", name="Main navigation")
    expect(nav).to_be_visible()

    version = page.get_by_role("status", name="Version")
    expect(version).to_have_text(re.compile(r"^v\d+\.\d+\.\d+$"))
    expect(page.locator(".rail-credit")).to_contain_text("developed by @bparlan")

    expect(nav.get_by_role("button", name="Ideas", exact=True)).to_be_visible()
    expect(nav.get_by_role("button", name="Contents", exact=True)).to_be_visible()
    expect(nav.get_by_role("button", name="Brand Ledger", exact=True)).to_be_visible()
    expect(nav.get_by_role("button", name="Platforms", exact=True)).to_be_visible()
    expect(nav.get_by_role("button", name="Scheduler", exact=True)).to_be_visible()

    expect(nav.locator("#status-mode")).to_have_text(re.compile(r"^(?:OFF|DRY|LIVE)$"))
    expect(nav.locator("#status-publish")).to_have_text(re.compile(r"^(?:ON|OFF)$"))
    expect(nav.locator("#status-sessions")).to_have_text(re.compile(r"^(?:\d+/\d+|—)$"))
    expect(nav.locator("#status-review")).to_have_text(re.compile(r"^(?:\d+|—)$"))
    expect(nav.locator("#status-approved")).to_have_text(re.compile(r"^(?:\d+|—)$"))

    expect(page.get_by_role("region", name="Runtime status")).to_have_count(0)
