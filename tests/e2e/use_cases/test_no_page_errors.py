"""Use-case: every dashboard section opens without an uncaught script error.

The dashboard is a set of ES modules (``frontend/static/*.js``). A missing
import or a module that throws while loading leaves the page half-wired
without failing any one feature test, so this walks every sidebar section and
fails on the first uncaught error.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import PAGE_OF, menu, open_view

pytestmark = pytest.mark.e2e


def test_every_section_opens_without_a_page_error(
    page: Page, dashboard_base_url: str
) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    page.goto(f"{dashboard_base_url}/")
    expect(menu(page).get_by_role("button")).to_have_count(5)
    for name in (*PAGE_OF, "Inbox"):
        open_view(page, name)
        page.wait_for_load_state("networkidle")

    assert errors == []
