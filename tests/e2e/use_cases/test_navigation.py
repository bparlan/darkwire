"""Use-case: left menubar switches between Ideas, Contents, Brands, Platforms,
and Scheduler.

Guards the navigation contract: five sidebar sections, Ideas active by
default, view swapping without a page reload, and the mobile collapse toggle.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def _nav(page: Page):
    return page.get_by_role("navigation", name="Main navigation")


def _view(page: Page, name: str):
    return page.get_by_role("region", name=name)


def test_sidebar_exposes_five_sections_with_ideas_active(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    nav = _nav(page)
    expect(nav).to_be_visible()
    for name in ("Ideas", "Contents", "Brand Ledger", "Platforms", "Scheduler"):
        expect(nav.get_by_role("button", name=name, exact=True)).to_be_visible()

    expect(nav.get_by_role("button", name="Ideas", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    expect(_view(page, "Ideas view")).to_be_visible()
    expect(_view(page, "Contents view")).to_be_hidden()
    expect(_view(page, "Brand Ledger view")).to_be_hidden()
    expect(_view(page, "Platforms view")).to_be_hidden()
    expect(_view(page, "Scheduler view")).to_be_hidden()


def test_contents_section_lists_append_only_drafts(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    _nav(page).get_by_role("button", name="Contents", exact=True).click()

    contents_view = _view(page, "Contents view")
    expect(contents_view).to_be_visible()
    expect(_view(page, "Ideas view")).to_be_hidden()
    expect(
        _nav(page).get_by_role("button", name="Contents", exact=True)
    ).to_have_attribute("aria-current", "page")

    expect(contents_view).to_contain_text("Latest draft per idea and platform")
    expect(contents_view).to_contain_text("Spec")
    expect(
        contents_view.get_by_role("button", name="Apply filters", exact=True)
    ).to_be_visible()
    expect(contents_view.get_by_label("Latest only")).to_be_checked()


def test_brands_section_exposes_the_add_form(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    nav = _nav(page)
    expect(nav.get_by_role("button", name="Brand Ledger", exact=True)).to_be_visible()
    nav.get_by_role("button", name="Brand Ledger", exact=True).click()

    brands_view = _view(page, "Brand Ledger view")
    expect(brands_view).to_be_visible()
    expect(_view(page, "Ideas view")).to_be_hidden()
    expect(
        nav.get_by_role("button", name="Brand Ledger", exact=True)
    ).to_have_attribute("aria-current", "page")

    add_form = brands_view.get_by_role("group", name="Add brand")
    expect(add_form.get_by_label("Include archived")).to_be_visible()
    expect(add_form.get_by_role("button", name="Add brand", exact=True)).to_be_visible()
    expect(
        add_form.get_by_role("button", name="Refresh Ledger", exact=True)
    ).to_be_visible()

    for column in ("Brand", "mastodon", "x", "Checked", "Actions"):
        expect(
            brands_view.get_by_role("columnheader", name=column, exact=True)
        ).to_be_visible()

    add_form.get_by_role("button", name="Add brand", exact=True).click()
    brand_dialog = page.get_by_role("dialog", name="Add brand")
    expect(brand_dialog).to_be_visible()
    brand_dialog.get_by_label("Key", exact=True).fill("navbrand")
    brand_dialog.get_by_label("Display name", exact=True).fill("Nav Brand")
    brand_dialog.get_by_role("button", name="Save brand", exact=True).click()

    row = brands_view.get_by_role("row").filter(has_text="{{brand:navbrand}}")
    expect(row).to_be_visible()
    rename = row.get_by_role("button", name="Rename navbrand")
    mark_checked = row.get_by_role("button", name="Mark navbrand handles checked now")
    expect(rename).to_be_visible()
    expect(mark_checked).to_be_visible()

    mark_checked.click()
    expect(row.locator(".chip")).to_have_text("checked")

    rename.click()
    rename_dialog = page.get_by_role("dialog", name="Rename navbrand")
    expect(rename_dialog).to_be_visible()
    rename_dialog.get_by_label("Display name", exact=True).fill("Nav Brand Renamed")
    rename_dialog.get_by_role("button", name="Save name", exact=True).click()
    expect(row).to_contain_text("Nav Brand Renamed")


def test_platforms_section_lists_supported_platforms(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    _nav(page).get_by_role("button", name="Platforms", exact=True).click()

    platforms_view = _view(page, "Platforms view")
    expect(platforms_view).to_be_visible()
    expect(_view(page, "Ideas view")).to_be_hidden()
    expect(
        _nav(page).get_by_role("button", name="Platforms", exact=True)
    ).to_have_attribute("aria-current", "page")

    expect(platforms_view).to_contain_text("Mastodon")
    expect(platforms_view).to_contain_text("500")
    expect(platforms_view).to_contain_text("LinkedIn")
    expect(platforms_view).to_contain_text("3000")
    expect(platforms_view).to_contain_text("X (Twitter)")
    expect(platforms_view).to_contain_text("280")
    expect(platforms_view).to_contain_text("session.json")

    cards = platforms_view.locator(".platform-card")
    expect(cards).to_have_count(9)

    first = cards.nth(0).bounding_box()
    second = cards.nth(1).bounding_box()
    third = cards.nth(2).bounding_box()
    assert first and second and third
    assert abs(first["y"] - second["y"]) < 2
    assert abs(first["width"] - second["width"]) < 2
    assert third["y"] > first["y"] + first["height"] - 2

    for label in (
        "Mastodon",
        "LinkedIn",
        "X (Twitter)",
        "Threads",
        "Bluesky",
        "Facebook Pages",
    ):
        card = cards.filter(has_text=label)
        expect(card).to_have_count(1)
        expect(card.get_by_role("button", name=f"Connect {label}")).to_be_visible()
        expect(card.get_by_role("button", name=f"Check {label}")).to_be_visible()
        expect(card.get_by_role("button", name=f"Remove {label}")).to_be_visible()


def test_scheduler_section_shows_runtime_contract(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    _nav(page).get_by_role("button", name="Scheduler", exact=True).click()

    scheduler_view = _view(page, "Scheduler view")
    expect(scheduler_view).to_be_visible()
    expect(_view(page, "Ideas view")).to_be_hidden()

    expect(scheduler_view).to_contain_text("60 seconds")
    expect(scheduler_view).to_contain_text("at most one publish per tick")
    expect(scheduler_view).to_contain_text("Approved, unpaused content")
    expect(scheduler_view).to_contain_text("Scheduler is off")


def test_sidebar_collapses_on_mobile(page: Page, dashboard_base_url: str) -> None:
    page.set_viewport_size({"width": 375, "height": 667})
    page.goto(f"{dashboard_base_url}/")

    toggle = page.get_by_role("button", name="Toggle navigation menu")
    expect(toggle).to_be_visible()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(_nav(page)).to_be_hidden()

    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(_nav(page)).to_be_visible()

    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(_nav(page)).to_be_hidden()
