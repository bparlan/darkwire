"""Use-case: letters for the menu and the tabs, and the colour theme (M50S5)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from .nav import tab

pytestmark = pytest.mark.e2e


@pytest.fixture
def black_again(page: Page, dashboard_base_url: str) -> Iterator[None]:
    yield
    page.request.delete(f"{dashboard_base_url}/api/settings/theme")


def _open(page: Page, view: str) -> None:
    expect(page.locator(f"#view-{view}")).to_be_visible()


def test_letters_open_pages_and_tabs(page: Page, dashboard_base_url: str) -> None:
    page.goto(dashboard_base_url)
    _open(page, "today")
    for key, view in (
        ("l", "ideas"),
        ("Shift+N", "notes"),
        ("Shift+D", "contents"),
        ("c", "week"),
        ("Shift+H", "history"),
        ("i", "inbox"),
        ("s", "platforms"),
        ("Shift+S", "settings"),
        ("t", "today"),
        ("Shift+R", "review"),
    ):
        page.keyboard.press(key)
        _open(page, view)
    expect(tab(page, "Review")).to_contain_text("⇧R")


def test_every_letter_is_used_once(page: Page, dashboard_base_url: str) -> None:
    page.goto(dashboard_base_url)
    keys = page.evaluate(
        "() => [...document.querySelectorAll('.nav-item')].map(n =>"
        " [n.dataset.page || 'menu', n.getAttribute('aria-keyshortcuts')])"
    )
    assert len(keys) == 23 and all(key for _, key in keys)
    assert len({tuple(pair) for pair in keys}) == len(keys)


def test_no_letter_works_while_typing(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/#notes")
    page.locator("#note-input").fill("")
    page.locator("#note-input").press_sequentially("still")
    _open(page, "notes")
    expect(page.locator("#note-input")).to_have_value("still")
    page.keyboard.press("Escape")
    page.locator("#note-input").fill("")


def test_a_theme_is_saved_and_there_from_the_first_line(
    page: Page, dashboard_base_url: str, black_again: None
) -> None:
    page.goto(f"{dashboard_base_url}/#settings")
    root = page.locator("html")
    expect(root).not_to_have_attribute("data-theme", "dracula")
    page.get_by_label("Theme", exact=True).select_option(label="Dracula")
    page.get_by_role("button", name="Save 1 change").click()
    expect(root).to_have_attribute("data-theme", "dracula")
    expect(page.locator("body")).to_have_css("background-color", "rgb(33, 34, 44)")

    page.route("**/api/**", lambda route: route.abort())  # before any answer
    page.reload()
    expect(root).to_have_attribute("data-theme", "dracula")


def test_the_left_panels_boxes_and_buttons_match(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(dashboard_base_url)
    expect(page.locator("#live-updated")).to_contain_text("Updated")
    high = "nodes => nodes.map(n => Math.round(n.getBoundingClientRect().height))"
    buttons = page.locator(".rail-new button:visible, .rail-nav .nav-item")
    assert len(set(buttons.evaluate_all(high))) == 1
    boxes = page.locator(".live-box--needs, .live-box--status")
    assert len(set(boxes.evaluate_all(high))) == 1
