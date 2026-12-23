"""How the browser tests move through the dashboard: the menu, then the tab."""

from __future__ import annotations

from playwright.sync_api import Locator, Page, expect

#: Tab name -> menu entry (``frontend/static/views.js``).
PAGE_OF = {
    "Overview": "Today",
    "Review": "Today",
    "Suggestions": "Today",
    "Ideas": "Library",
    "Contents": "Library",
    "Topics": "Library",
    "Brand Ledger": "Library",
    "Scheduler": "Calendar",
    "Timeline": "Calendar",
    "Stats": "Calendar",
    "Platforms": "Setup",
    "Settings": "Setup",
}


def menu(page: Page) -> Locator:
    return page.get_by_role("navigation", name="Main navigation")


def tab(page: Page, name: str) -> Locator:
    tabs = page.get_by_role("navigation", name="Page tabs")
    return tabs.get_by_role("button", name=name, exact=True)


def open_view(page: Page, name: str) -> None:
    """Open a tab the way the operator does; ``Inbox`` has no tabs."""
    menu(page).get_by_role("button", name=PAGE_OF.get(name, name), exact=True).click()
    if name in PAGE_OF:
        tab(page, name).click()
        expect(tab(page, name)).to_have_attribute("aria-current", "page")
