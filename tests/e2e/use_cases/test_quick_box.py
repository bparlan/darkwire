"""Use-case: the quick box, one pasted text becomes an idea (M39S1)."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

LINK = "https://quick.example/register?ref=me"


def _ideas(page: Page, base: str, words: str) -> list[dict]:
    return page.request.get(f"{base}/api/ideas", params={"q": words}).json()


def test_paste_enter_done(page: Page, dashboard_base_url: str) -> None:
    base = dashboard_base_url
    old = page.request.post(
        f"{base}/api/ideas",
        data={
            "topic": "E2E Quick Ref",
            "content": "Old angle.",
            "platforms": ["mastodon"],
            "link_url": LINK,
            "category": "RefLink",
        },
    ).json()["idea_id"]
    page.goto(f"{base}/#history")
    page.keyboard.press("n")
    box = page.get_by_role("dialog", name="New idea")
    text = box.get_by_label("Content", exact=True)
    expect(text).to_be_focused()
    expect(box.get_by_label("Topic", exact=True)).to_be_hidden()

    # A link alone says nothing a post could be made from.
    text.fill(LINK)
    page.keyboard.press("Enter")
    expect(box).to_contain_text("Write a few words")

    text.fill(f"A new angle on it. {LINK} #Quick")
    line = box.get_by_role("group", name="What was read from the text")
    for part in ("E2E Quick Ref", "Referral links · every 4 weeks", "quick.example"):
        expect(line.get_by_role("button", name=part)).to_be_visible()
    join = box.get_by_role("checkbox", name=re.compile("Add to campaign E2E Quick"))
    expect(join).not_to_be_checked()
    join.check()
    text.focus()
    page.keyboard.press("Enter")

    # It is added where you are; the drafts follow by themselves.
    expect(box).to_be_hidden()
    expect(page.get_by_role("region", name="History view")).to_be_visible()
    note = page.get_by_role("region", name="Undo", exact=True)
    expect(note).to_contain_text("E2E Quick Ref added")
    [idea] = _ideas(page, base, "A new angle on it")
    assert idea["base_content"] == "A new angle on it."
    assert (idea["link_url"], idea["hashtags"]) == (LINK, ["#Quick"])
    [first] = [row for row in _ideas(page, base, "Old angle") if row["id"] == old]
    assert idea["campaign_id"] and idea["campaign_id"] == first["campaign_id"]
    page.goto(f"{base}/#ideas/{idea['id']}")
    page.get_by_role("button", name="Drafts of E2E Quick Ref").click()
    cards = page.locator(f"#idea-detail-{idea['id']} .content-card")
    expect(cards).to_have_count(len(idea["platforms"]))


def test_drafts_written_while_in_a_field_show_after_it(
    page: Page, dashboard_base_url: str
) -> None:
    base = dashboard_base_url
    created = page.request.post(
        f"{base}/api/ideas",
        data={"topic": "E2E late", "content": "Late.", "platforms": ["mastodon"]},
    )
    idea_id = created.json()["idea_id"]
    page.goto(f"{base}/#ideas/{idea_id}")
    page.get_by_role("button", name="Drafts of E2E late").click()
    cards = page.locator(f"#idea-detail-{idea_id} .content-card")
    expect(cards).to_have_count(0)
    page.request.post(f"{base}/api/ideas/{idea_id}/platforms/mastodon/draft")

    # The panel's poll says the writing began, then ended, while in a field.
    page.keyboard.press("n")
    text = page.get_by_role("dialog", name="New idea").get_by_label(
        "Content", exact=True
    )
    expect(text).to_be_focused()
    for writing in ([idea_id], []):
        page.evaluate(
            "writing => document.dispatchEvent(new CustomEvent('autonomedia:rail', "
            "{ detail: { background: { writing, running: [], queued: 0 } } }))",
            writing,
        )
    expect(cards).to_have_count(0)
    page.keyboard.press("Escape")
    expect(cards).to_have_count(1)


def test_a_part_opens_the_form_and_undo_archives(
    page: Page, dashboard_base_url: str
) -> None:
    base = dashboard_base_url
    page.goto(f"{base}/#ideas")
    page.keyboard.press("n")
    box = page.get_by_role("dialog", name="New idea")
    text = box.get_by_label("Content", exact=True)
    text.press_sequentially("Quick undo words.")
    page.keyboard.press("Shift+Enter")
    text.press_sequentially("#One")
    line = box.get_by_role("group", name="What was read from the text")
    expect(line.get_by_role("button", name="#One")).to_be_visible()
    page.keyboard.press("Enter")
    expect(box).to_be_hidden()
    row = page.locator(".idea-row").filter(has_text="Quick undo words")
    expect(row).to_have_count(1)
    page.keyboard.press("z")
    expect(row).to_have_count(0)

    page.keyboard.press("n")
    expect(text).to_have_value("")
    text.fill("Other quick words. https://plain.example/post")
    line.get_by_role("button", name="Other quick words").click()
    expect(box.get_by_label("Topic", exact=True)).to_be_focused()
    expect(text).to_have_value("Other quick words.")
    expect(box.get_by_label("Link", exact=True)).to_have_value(
        "https://plain.example/post"
    )
    # Unfolded, Enter is a new line again.
    text.focus()
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    expect(text).to_have_value("Other quick words.\n")
