"""Use-case: connect Telegram, and turn what was sent into an idea (M45S1)."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.use_cases.nav import open_view

pytestmark = pytest.mark.e2e

ADA = {"type": "user", "sender_user": {"id": 7, "first_name": "Ada"}, "date": 1000}


def _send(page: Page, base: str, **message: Any) -> list[dict[str, Any]]:
    answer: list[dict[str, Any]] = page.request.post(
        f"{base}/fake/telegram", data=message
    ).json()
    return answer


def _note(page: Page, words: str) -> Locator:
    view = page.get_by_role("region", name="Notes view")
    return view.get_by_role("listitem").filter(has_text=words)


def _wait_for(page: Page, base: str, words: str) -> Locator:
    """Read the page again until the message has become a note."""
    page.wait_for_function(
        """async ([url, words]) => {
            const { notes } = await (await fetch(url)).json();
            return notes.some((n) => `${n.text}${n.theirs}`.includes(words));
        }""",
        arg=[f"{base}/api/notes", words],
    )
    open_view(page, "Today")
    open_view(page, "Notes")
    return _note(page, words)


def test_from_telegram_to_an_idea(page: Page, telegram_base_url: str) -> None:
    base = telegram_base_url
    page.goto(base)
    open_view(page, "Notes")
    line = page.get_by_role("group", name="Telegram")
    line.get_by_role("button", name="Connect Telegram").click()
    link = line.get_by_role("link", name="Open Telegram")
    code = (link.get_attribute("href") or "").split("?start=")[1]
    _send(page, base, text=f"/start {code}")
    expect(line).to_contain_text("Telegram is connected (Op)")

    # Someone else's words: kept, but no idea without the operator's own.
    _send(page, base, text="Vesting: https://ex.com/v.", forward_origin=ADA)
    note = _wait_for(page, base, "Vesting")
    expect(note).to_contain_text("from Telegram")
    expect(note.get_by_label("Someone else’s words (Ada)")).to_be_visible()
    expect(note.get_by_role("button", name="Make an idea")).to_have_count(0)
    note.get_by_role("button", name="Add your thoughts").click()
    page.get_by_label("Note text").fill("Vesting is a promise.")
    page.get_by_role("button", name="Save").click()
    note = _note(page, "Vesting is a promise.")
    note.get_by_role("button", name="Make an idea").click()
    box = page.locator("#content-input")
    expect(box).to_have_value("Vesting is a promise.\n\nhttps://ex.com/v")
    page.keyboard.press("Escape")

    # A long paste: the page asks whose words they are.
    _send(page, base, text="My long story. " * 40)
    note = _wait_for(page, base, "My long story.")
    expect(note).to_contain_text("Whose words are these?")
    note.get_by_role("button", name="Mine").click()
    expect(note.get_by_role("button", name="Make an idea")).to_be_visible()

    line.get_by_role("button", name="Disconnect Telegram").click()
    page.get_by_role("dialog").get_by_role("button", name="Disconnect").click()
    expect(line.get_by_role("button", name="Connect Telegram")).to_be_visible()
