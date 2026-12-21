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


def test_a_non_http_approval_url_is_shown_as_text_not_a_link(
    page: Page, dashboard_base_url: str
) -> None:
    # Audit v3.0 C8: Neynar's approval_url goes into href only when it is http(s).
    import json

    step = {
        "flow_id": "f1",
        "platform": "farcaster",
        "method": "wallet",
        "step": "sign_typed_data",
        "address": "0x" + "1" * 40,
        "typed_data": {"message": {}},
        "account": "@me (fid 42)",
        "note": "",
    }
    done = {
        "platform": "farcaster",
        "connected": False,
        "detail": "approve the signer in the Farcaster app to finish",
        "approval_url": "javascript:alert(1)",
        "qr_svg": "",
    }
    page.route(
        "**/api/connect/start",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(step)
        ),
    )
    page.route(
        "**/api/connect/finish",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(done)
        ),
    )
    page.goto(f"{dashboard_base_url}/")
    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Platforms", exact=True
    ).click()
    page.get_by_role("button", name="Connect Farcaster").click()
    dialog = page.get_by_role("dialog", name="Connect Farcaster")
    dialog.get_by_label("FID of the account that signs (yours)").fill("42")
    dialog.get_by_role("button", name="Continue").click()
    dialog.get_by_label("Signature (only if you signed elsewhere)").fill("0xabc")
    dialog.get_by_role("button", name="Use pasted signature").click()

    expect(dialog).to_contain_text("javascript:alert(1)")
    expect(dialog.locator("a[href^='javascript']")).to_have_count(0)
