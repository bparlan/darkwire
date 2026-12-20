"""Use-case: connect Lens from the Platforms page without a recovery phrase."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_the_lens_card_opens_the_connect_dialog(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Platforms", exact=True
    ).click()

    page.get_by_role("button", name="Connect Lens").click()

    dialog = page.get_by_role("dialog", name="Connect Lens")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("No recovery phrase")
    address = dialog.get_by_label(
        "Wallet address that owns or manages your Lens account"
    )
    expect(address).to_be_visible()

    # An empty address is refused in the page; nothing is sent.
    dialog.get_by_role("button", name="Continue").click()
    expect(dialog).to_contain_text("Fill this in first.")

    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_be_hidden()
