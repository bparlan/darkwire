"""Use-case: the operator tunes the runtime from Setup → Settings (M40S3).

The everyday settings come first, the others are behind Advanced, a search finds
any of them, and one Save bar holds every change.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Locator, Page, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e


def _open_settings(page: Page, base_url: str) -> Locator:
    page.goto(f"{base_url}/")
    open_view(page, "Settings")
    view = page.get_by_role("region", name="Settings view")
    expect(view.locator('[data-setting="timezone"]')).to_be_visible()
    return view


def _rows(page: Page, base_url: str) -> dict[str, dict]:
    rows = page.request.get(f"{base_url}/api/settings").json()["settings"]
    return {row["key"]: row for row in rows}


def _bar(view: Locator) -> Locator:
    return view.get_by_role("region", name="Unsaved changes")


def test_every_setting_is_in_one_place(page: Page, dashboard_base_url: str):
    rows = _rows(page, dashboard_base_url)
    view = _open_settings(page, dashboard_base_url)

    for key, row in rows.items():
        expected = 0 if row["place"] == "platforms" else 1
        expect(page.locator(f'[data-setting="{key}"]')).to_have_count(expected)
    expect(view.locator('[data-setting="backups_keep"]')).to_be_hidden()
    view.get_by_text("Advanced (").click()
    expect(view.locator('[data-setting="backups_keep"]')).to_be_visible()
    expect(_bar(view)).to_be_hidden()


def test_one_bar_saves_changes_from_everywhere(page: Page, dashboard_base_url: str):
    view = _open_settings(page, dashboard_base_url)
    zone = page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")
    view.get_by_role("button", name="Use browser timezone").click()
    view.get_by_text("Advanced (").click()
    view.get_by_label("Backups to keep", exact=True).fill("9")
    changed = 1 if zone == "UTC" else 2
    if changed == 2:
        expect(_bar(view)).to_contain_text("Timezone, Backups to keep")

    # Another tab and back: the changes are still there.
    open_view(page, "Categories")
    open_view(page, "Settings")
    expect(view.get_by_label("Backups to keep", exact=True)).to_have_value("9")
    _bar(view).get_by_role("button", name="Save").click()
    expect(view.locator("#settings-status")).to_contain_text("Saved:")
    expect(_bar(view)).to_be_hidden()
    rows = _rows(page, dashboard_base_url)
    assert (rows["backups_keep"]["value"], rows["timezone"]["value"]) == (9, zone)

    # Reset one while another waits to be saved; both can be taken back.
    view.get_by_label("Gap on one platform").fill("77")
    view.get_by_role("button", name="Reset Backups to keep").click()
    expect(view.get_by_label("Backups to keep", exact=True)).to_have_value("14")
    expect(view.get_by_label("Gap on one platform")).to_have_value("77")
    page.locator("#undo-button").click()
    expect(view.get_by_label("Backups to keep", exact=True)).to_have_value("9")
    _bar(view).get_by_role("button", name="Discard").click()
    expect(view.get_by_label("Gap on one platform")).to_have_value("90")
    expect(_bar(view)).to_be_hidden()
    for key in ("backups_keep", "timezone"):
        page.request.delete(f"{dashboard_base_url}/api/settings/{key}")


def test_a_refused_value_is_explained_and_nothing_is_saved(
    page: Page, dashboard_base_url: str
):
    view = _open_settings(page, dashboard_base_url)
    view.get_by_label("Timezone", exact=True).fill("UTC+2")
    view.get_by_label("Gap on one platform").fill("60")
    _bar(view).get_by_role("button", name="Save 2 changes").click()

    error = view.locator('[data-setting="timezone"] .field-error')
    expect(error).to_contain_text("IANA")
    expect(_bar(view)).to_be_visible()
    rows = _rows(page, dashboard_base_url)
    assert rows["sched_min_gap_minutes"]["value"] == 90


def test_the_search_reaches_advanced_and_the_platform_cards(
    page: Page, dashboard_base_url: str
):
    view = _open_settings(page, dashboard_base_url)
    search = view.get_by_role("searchbox", name="Find a setting")
    search.fill("backups")
    expect(view.locator('[data-setting="backups_keep"]')).to_be_visible()
    expect(view.locator('[data-setting="timezone"]')).to_be_hidden()
    search.fill("nonsense")
    expect(view.get_by_text("No setting matches.")).to_be_visible()
    search.fill("")
    expect(view.locator('[data-setting="timezone"]')).to_be_visible()
    expect(view.locator('[data-setting="backups_keep"]')).to_be_hidden()

    search.fill("daily limit")
    expect(view).to_contain_text("On each platform's card: Daily cap per platform")
    view.get_by_role("button", name="Open Platforms").click()
    expect(page.get_by_role("region", name="Platforms view")).to_be_visible()
