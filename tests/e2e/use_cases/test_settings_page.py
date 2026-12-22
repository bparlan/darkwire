"""Use-case: the operator tunes the runtime from the Settings page.

The page is generated from ``GET /api/settings``: every registry key gets a
field, the timezone can be taken from the browser, and a saved value shows
its source after a reload.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def _open_settings(page: Page, base_url: str):
    page.goto(f"{base_url}/")
    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Settings", exact=True
    ).click()
    view = page.get_by_role("region", name="Settings view")
    expect(view).to_be_visible()
    return view


def test_every_registry_setting_has_a_field(page: Page, dashboard_base_url: str):
    keys = [
        row["key"]
        for row in page.request.get(f"{dashboard_base_url}/api/settings").json()[
            "settings"
        ]
    ]
    view = _open_settings(page, dashboard_base_url)

    for key in keys:
        expect(view.locator(f'[data-setting="{key}"]')).to_have_count(1)


def test_browser_timezone_is_saved_and_survives_a_reload(
    page: Page, dashboard_base_url: str
):
    view = _open_settings(page, dashboard_base_url)
    browser_zone = page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")

    view.get_by_role("button", name="Use browser timezone").click()
    expect(view.get_by_label("Timezone", exact=True)).to_have_value(browser_zone)
    view.get_by_role("button", name="Save General").click()
    expect(view.locator("#settings-status")).to_contain_text("Saved")

    view = _open_settings(page, dashboard_base_url)
    field = view.locator('[data-setting="timezone"]')
    expect(field.get_by_label("Timezone", exact=True)).to_have_value(browser_zone)
    expect(field).to_contain_text("saved")

    field.get_by_role("button", name="Reset Timezone").click()
    expect(field.get_by_label("Timezone", exact=True)).to_have_value("UTC")


def test_an_invalid_timezone_is_explained_not_saved(
    page: Page, dashboard_base_url: str
):
    view = _open_settings(page, dashboard_base_url)
    field = view.get_by_label("Timezone", exact=True)

    field.fill("UTC+2")
    view.get_by_role("button", name="Save General").click()

    expect(view.locator('[data-setting="timezone"] .field-error')).to_contain_text(
        "IANA"
    )
