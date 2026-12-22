"""Use-case: connect Lens from the Platforms page without a recovery phrase."""

from __future__ import annotations

import pytest
from playwright.sync_api import Locator, Page, Route, expect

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


def _open_connect(page: Page, base_url: str, platform: str) -> Locator:
    page.goto(f"{base_url}/")
    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Platforms", exact=True
    ).click()
    # A platform posting through the browser has no Connect dialog button, so
    # open the dialog itself: these tests are about its steps.
    page.evaluate(
        "p => import('/static/connect_dialog.js').then(m => m.openConnectDialog(p))",
        platform.lower(),
    )
    return page.get_by_role("dialog", name=f"Connect {platform}")


def test_mastodon_shows_an_example_of_what_to_type(
    page: Page, dashboard_base_url: str
) -> None:
    dialog = _open_connect(page, dashboard_base_url, "Mastodon")
    server = dialog.get_by_label("Your Mastodon handle or server")
    server.fill("siyah")
    expect(dialog).to_contain_text("Example: @you@mastodon.social")
    dialog.get_by_role("button", name="Continue").click()
    expect(dialog).to_contain_text("which Mastodon server is that on?")


def test_a_wallet_with_several_lens_accounts_gets_a_list(
    page: Page, dashboard_base_url: str
) -> None:
    sent: list[dict[str, str]] = []
    wallet, second = "0x" + "1" * 40, "0x" + "3" * 40

    def start(route: Route) -> None:
        sent.append(route.request.post_data_json)
        if len(sent) == 1:
            route.fulfill(
                json={
                    "step": "choose_account",
                    "address": wallet,
                    "accounts": [
                        {"address": "0x" + "2" * 40, "handle": "@peace", "owned": True},
                        {"address": second, "handle": "@me", "owned": False},
                    ],
                }
            )
        else:
            route.fulfill(
                json={
                    "step": "sign_message",
                    "flow_id": "f1",
                    "address": wallet,
                    "account": "@me",
                    "message": "Sign in to Lens",
                }
            )

    page.route("**/api/connect/start", start)
    dialog = _open_connect(page, dashboard_base_url, "Lens")
    dialog.get_by_label("Wallet address that owns or manages your Lens account").fill(
        wallet
    )
    dialog.get_by_role("button", name="Continue").click()
    dialog.get_by_role("radio", name="@me").check()
    dialog.get_by_role("button", name="Continue").click()

    expect(dialog).to_contain_text(f"Sign as {wallet} for @me.")
    assert sent[1]["account"] == second


def test_bluesky_finishes_by_itself_without_a_code(
    page: Page, dashboard_base_url: str
) -> None:
    flow = {"flow_id": "f1", "state": "pending", "detail": ""}
    page.route(
        "**/api/connect/start",
        lambda route: route.fulfill(
            json={
                "step": "open_url",
                "flow_id": "f1",
                "url": "https://auth.test/authorize",
                "redirects": True,
                "note": "",
            }
        ),
    )
    page.route("**/api/connect/flow/f1", lambda route: route.fulfill(json=flow))
    dialog = _open_connect(page, dashboard_base_url, "Bluesky")
    dialog.get_by_label("Your Bluesky handle").fill("me.bsky.social")
    dialog.get_by_role("button", name="Continue").click()

    expect(dialog).to_contain_text("Waiting for you to approve")
    expect(dialog.get_by_role("textbox")).to_have_count(0)  # behind the fallback
    flow["detail"] = "Bluesky refused: access_denied"
    expect(dialog).to_contain_text("Not connected: Bluesky refused: access_denied")

    flow.update(state="finished", detail="connected as @me.bsky.social (OAuth)")
    expect(dialog).to_contain_text("connected as @me.bsky.social (OAuth)")
    expect(dialog.get_by_role("link", name="Open the authorize page")).to_have_count(0)


SIGN_WALLET = "0x" + "aB" * 20

#: A wallet that, like the real ones, refuses to sign for a page it is not
#: connected to; ``window.offered`` is the account selected in it.
FAKE_WALLET = """
window.offered = '%s';
window.calls = [];
let connected = false;
window.ethereum = { request: async ({ method, params }) => {
    window.calls.push([method, params]);
    if (method === 'eth_requestAccounts') { connected = true; return [window.offered]; }
    if (!connected) throw { code: 4100, message: 'not authorized' };
    return '0xsigned';
} };
"""


def _lens_sign_step(page: Page, base_url: str) -> Locator:
    page.route(
        "**/api/connect/start",
        lambda route: route.fulfill(
            json={
                "step": "sign_message",
                "flow_id": "f1",
                "address": SIGN_WALLET,
                "account": "@me",
                "message": "Sign in\nto Lens",
                "note": "",
            }
        ),
    )
    dialog = _open_connect(page, base_url, "Lens")
    dialog.get_by_label("Wallet address that owns or manages your Lens account").fill(
        SIGN_WALLET
    )
    dialog.get_by_role("button", name="Continue").click()
    return dialog


def test_the_wallet_is_connected_before_it_signs(
    page: Page, dashboard_base_url: str
) -> None:
    sent: list[dict[str, str]] = []

    def finish(route: Route) -> None:
        sent.append(route.request.post_data_json)
        route.fulfill(json={"connected": True, "detail": "signed in to @me"})

    page.route("**/api/connect/finish", finish)
    page.add_init_script(FAKE_WALLET % ("0x" + "9" * 40))
    dialog = _lens_sign_step(page, dashboard_base_url)

    sign = dialog.get_by_role("button", name="Sign in browser wallet")
    sign.click()
    expect(dialog).to_contain_text("Switch to that account in the wallet")
    assert not sent

    page.evaluate("a => { window.offered = a; }", SIGN_WALLET.lower())
    sign.click()
    expect(dialog).to_contain_text("signed in to @me")
    assert sent[0]["signature"] == "0xsigned"
    method, params = page.evaluate("window.calls.at(-1)")
    assert method == "personal_sign"
    assert params == ["0x" + b"Sign in\nto Lens".hex(), SIGN_WALLET]


def test_without_a_wallet_the_dialog_says_how_to_sign(
    page: Page, dashboard_base_url: str
) -> None:
    dialog = _lens_sign_step(page, dashboard_base_url)

    expect(dialog).to_contain_text("This browser has no wallet extension")
    expect(dialog).to_contain_text(dashboard_base_url)
    expect(
        dialog.get_by_role("link", name="Etherscan's signature page")
    ).to_be_visible()
    expect(dialog.get_by_role("button", name="Copy message")).to_be_visible()
    expect(dialog.get_by_role("button", name="Sign in")).to_have_count(0)


@pytest.mark.parametrize("unset", [["THREADS_APP_ID", "THREADS_APP_SECRET"], []])
def test_threads_explains_the_meta_app_until_it_is_set_up(
    page: Page, dashboard_base_url: str, unset: list[str]
) -> None:
    page.route(
        "**/api/connect/status",
        lambda route: route.fulfill(
            json={"platforms": [{"platform": "threads", "unset": unset}]}
        ),
    )
    with page.expect_response("**/api/connect/status"):
        dialog = _open_connect(page, dashboard_base_url, "Threads")

    link = dialog.get_by_role("link", name="Meta: create an app")
    if unset:
        expect(link).to_be_visible()
        expect(dialog).to_contain_text(
            "Not in .env yet: THREADS_APP_ID, THREADS_APP_SECRET"
        )
    else:
        expect(link).to_be_hidden()
