"""Use-case: with AI off the Chat view stays hidden (M30S1)."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_chat_is_hidden_while_ai_is_off(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")
    nav = page.get_by_role("navigation", name="Main navigation")
    expect(nav.get_by_role("button", name="Suggestions", exact=True)).to_be_visible()
    expect(page.locator("#nav-chat")).to_be_hidden()
