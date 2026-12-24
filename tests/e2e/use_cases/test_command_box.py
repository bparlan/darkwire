"""Use-case: find any page, campaign, setting or command with one key (M39S2)."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Locator, Page, expect

pytestmark = pytest.mark.e2e

KEY = "ControlOrMeta+k"


def _find(page: Page, text: str) -> Locator:
    """Open the box, type, and return its options."""
    page.keyboard.press(KEY)
    page.get_by_role("combobox", name="Page, campaign or command").fill(text)
    return page.get_by_role("listbox", name="Results").get_by_role("option")


def _idea(page: Page, base: str, topic: str) -> str:
    created = page.request.post(
        f"{base}/api/ideas",
        data={"topic": topic, "content": "Some words.", "platforms": ["mastodon"]},
    )
    return str(created.json()["idea_id"])


def _paused(page: Page, base: str, idea_id: str) -> bool:
    rows = page.request.get(f"{base}/api/ideas").json()
    return bool(next(row for row in rows if row["id"] == idea_id)["paused_at"])


def test_pages_open_by_their_new_and_old_names(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    box = page.get_by_role("dialog", name="Find a page, campaign or command")

    page.get_by_role("button", name="Find a page, campaign or command").click()
    expect(box.get_by_role("option")).to_have_count(17)  # every page, nothing typed
    page.keyboard.press("Escape")
    expect(box).to_be_hidden()

    for typed, view in (
        ("contents", "All drafts view"),
        ("ledger", "Brand Ledger view"),
        ("approve", "Review view"),
        ("connections", "Platforms view"),
    ):
        expect(_find(page, typed).first).to_be_visible()
        page.keyboard.press("Enter")
        expect(box).to_be_hidden()
        expect(page.get_by_role("region", name=view)).to_be_visible()

    # Arrows choose; the box also opens from inside a field, not over a dialog.
    page.goto(f"{dashboard_base_url}/#ideas")
    page.locator("#ideas-search").focus()
    options = _find(page, "")
    page.keyboard.press("ArrowDown")
    expect(options.nth(1)).to_have_attribute("aria-selected", "true")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    expect(options.last).to_have_attribute("aria-selected", "true")
    page.keyboard.press(KEY)
    expect(box).to_be_hidden()
    page.locator("#rail-new-idea").click()
    page.keyboard.press(KEY)
    expect(box).to_be_hidden()


def test_a_campaign_opens_and_its_commands_need_their_verb(
    page: Page, dashboard_base_url: str
) -> None:
    base, topic = dashboard_base_url, "Zebrafish notes"
    idea_id = _idea(page, base, topic)
    page.goto(f"{base}/#results")

    options = _find(page, "zebraf")
    expect(options).to_have_count(1)
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(f"#ideas/{idea_id}$"))

    expect(_find(page, "pause zebraf").first).to_contain_text(f"Pause {topic}")
    page.keyboard.press("Enter")
    expect(page.locator("#undo-text")).to_have_text(f"{topic} paused")
    assert _paused(page, base, idea_id)
    page.get_by_role("button", name="Undo").first.click()
    expect(page.locator("#undo-text")).to_have_text(f"Undone: {topic} paused")
    assert not _paused(page, base, idea_id)


def test_a_platform_turns_on_after_asking_and_off_with_undo(
    page: Page, dashboard_base_url: str
) -> None:
    base = dashboard_base_url

    def on() -> bool:
        rows = page.request.get(f"{base}/api/connections").json()
        return bool(next(r for r in rows if r["platform"] == "nostr")["on"])

    page.request.post(f"{base}/api/connections/nostr/switch", data={"on": False})
    page.goto(f"{base}/")
    expect(_find(page, "nostr on").first).to_contain_text("Turn Nostr on")
    page.keyboard.press("Enter")
    question = page.get_by_role("dialog", name="Turn Nostr on?")
    question.get_by_role("button", name="Cancel").click()
    assert not on()

    _find(page, "nostr on")
    page.keyboard.press("Enter")
    with page.expect_response("**/api/connections/nostr/switch"):
        question.get_by_role("button", name="Turn on").click()
    assert on()

    expect(_find(page, "nostr off").first).to_contain_text("Turn Nostr off")
    page.keyboard.press("Enter")
    expect(page.locator("#undo-text")).to_have_text("Nostr turned off")
    assert not on()
    with page.expect_response("**/api/connections/nostr/switch"):
        page.locator("#undo-button").click()
    assert on()
    page.request.post(f"{base}/api/connections/nostr/switch", data={"on": False})


def test_going_live_still_asks_and_a_setting_is_found(
    page: Page, dashboard_base_url: str
) -> None:
    base = dashboard_base_url
    page.goto(f"{base}/")
    expect(page.locator("#live-mode")).not_to_have_text("—")
    expect(_find(page, "live").first).to_contain_text("Mode: Live")
    page.keyboard.press("Enter")
    question = page.get_by_role("dialog", name="Switch to live?")
    expect(question).to_be_visible()
    question.get_by_role("button", name="Cancel").click()
    assert page.request.get(f"{base}/api/rail").json()["mode"]["value"] != "live"

    expect(_find(page, "posting windows").first).to_contain_text("Setting")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile("#settings/posting_windows$"))
    expect(page.locator('[data-setting="posting_windows"]')).to_be_in_viewport()

    options = _find(page, "qqqq")
    expect(options).to_have_count(0)
    expect(page.get_by_text("Nothing found.")).to_be_visible()
