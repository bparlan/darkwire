"""Use-case: five pages in the menu, their tabs, addresses and the Back button.

Guards the navigation contract (M37S1): the dashboard opens on Today, a menu
entry opens the page's first tab, every tab has an address that a reload keeps,
and the menu collapses on a phone.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, Route, expect

from use_cases.nav import menu, open_view, tab

pytestmark = pytest.mark.e2e


def _view(page: Page, name: str):
    return page.get_by_role("region", name=name)


def test_five_pages_with_today_open(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")

    buttons = menu(page).get_by_role("button")
    expect(buttons).to_have_count(5)
    for name in ("Today", "Library", "Calendar", "Inbox", "Setup"):
        expect(menu(page).get_by_role("button", name=name, exact=True)).to_be_visible()
    today = menu(page).get_by_role("button", name="Today", exact=True)
    expect(today).to_have_attribute("aria-current", "page")
    expect(_view(page, "Today view")).to_be_visible()
    expect(_view(page, "Ideas view")).to_be_hidden()

    menu(page).get_by_role("button", name="Library", exact=True).click()
    expect(_view(page, "Ideas view")).to_be_visible()
    expect(today).not_to_have_attribute("aria-current", "page")
    tabs = page.get_by_role("navigation", name="Page tabs").get_by_role("button")
    expect(tabs).to_have_text(
        [
            re.compile(n)
            for n in ("Ideas", "Notes", "Articles", "Site", "All dr", "Top", "Brand")
        ]
    )

    menu(page).get_by_role("button", name="Inbox", exact=True).click()
    expect(_view(page, "Inbox view")).to_be_visible()
    expect(page.get_by_role("navigation", name="Page tabs")).to_be_hidden()


def test_a_tab_has_an_address_and_back_works(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "History")
    expect(page).to_have_url(re.compile("#history$"))
    expect(page).to_have_title("History · ownwire")
    open_view(page, "Settings")

    page.go_back()  # Platforms, the first tab of Setup
    expect(_view(page, "Platforms view")).to_be_visible()
    page.go_back()
    expect(_view(page, "History view")).to_be_visible()
    expect(tab(page, "History")).to_have_attribute("aria-current", "page")
    page.go_forward()
    expect(_view(page, "Platforms view")).to_be_visible()

    page.reload()
    expect(_view(page, "Platforms view")).to_be_visible()
    page.goto(f"{dashboard_base_url}/#nonsense")
    page.reload()
    expect(_view(page, "Today view")).to_be_visible()


def test_new_idea_opens_from_any_page(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/#history")
    dialog = page.get_by_role("dialog", name="New idea")
    page.get_by_role("button", name="New idea, key n").click()
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(_view(page, "History view")).to_be_visible()
    page.keyboard.press("n")
    expect(dialog).to_be_visible()


def test_contents_section_lists_append_only_drafts(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    open_view(page, "All drafts")

    contents_view = _view(page, "All drafts view")
    expect(contents_view).to_be_visible()
    expect(_view(page, "Ideas view")).to_be_hidden()
    expect(tab(page, "All drafts")).to_have_attribute("aria-current", "page")

    contents_view.get_by_role("button", name="About All drafts").click()
    expect(contents_view.get_by_text("The newest text per idea")).to_be_visible()
    expect(contents_view).to_contain_text("Version")
    expect(
        contents_view.get_by_role("button", name="Apply filters", exact=True)
    ).to_be_visible()
    expect(contents_view.get_by_label("Latest only")).to_be_checked()


def test_a_late_answer_does_not_add_to_the_filtered_drafts(
    page: Page, dashboard_base_url: str
) -> None:
    held: list[Route] = []

    def answer(route: Route) -> None:
        if "q=" not in route.request.url:
            held.append(route)  # the page's first read, still under way
            return
        route.fulfill(json=[])

    page.route(re.compile(r"/api/contents(\?|$)"), answer)
    page.goto(f"{dashboard_base_url}/#contents")
    view = _view(page, "All drafts view")
    view.get_by_role("textbox", name="Search").fill("nothing like this")
    view.get_by_role("button", name="Apply filters", exact=True).click()
    empty = view.get_by_text("No drafts match these filters.")
    expect(empty).to_have_count(1)

    assert held
    for route in held:
        route.fulfill(json=[])
    page.wait_for_load_state("networkidle")
    expect(empty).to_have_count(1)


def test_brands_section_exposes_the_add_form(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    open_view(page, "Brand Ledger")

    brands_view = _view(page, "Brand Ledger view")
    expect(brands_view).to_be_visible()
    expect(_view(page, "Ideas view")).to_be_hidden()
    expect(tab(page, "Brand Ledger")).to_have_attribute("aria-current", "page")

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

    open_view(page, "Platforms")

    platforms_view = _view(page, "Platforms view")
    expect(platforms_view).to_be_visible()
    expect(_view(page, "Ideas view")).to_be_hidden()
    expect(tab(page, "Platforms")).to_have_attribute("aria-current", "page")

    expect(platforms_view).to_contain_text("Mastodon")
    expect(platforms_view).to_contain_text("500")
    expect(platforms_view).to_contain_text("LinkedIn")
    expect(platforms_view).to_contain_text("3000")
    expect(platforms_view).to_contain_text("X (Twitter)")
    expect(platforms_view).to_contain_text("280")
    expect(platforms_view).to_contain_text("Everything about a platform")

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

    open_view(page, "Scheduler")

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
    expect(menu(page)).to_be_hidden()

    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(menu(page)).to_be_visible()

    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(menu(page)).to_be_hidden()
