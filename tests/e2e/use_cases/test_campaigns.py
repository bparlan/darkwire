"""Use-case: join ideas on one topic from the Ideas page, and undo it (M38S1)."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import open_idea

pytestmark = pytest.mark.e2e


def test_join_leave_and_not_now(page: Page, dashboard_base_url: str) -> None:
    topic = "E2E campaign"
    ids = [
        page.request.post(
            f"{dashboard_base_url}/api/ideas",
            data={"topic": topic, "content": words, "platforms": ["mastodon"]},
        ).json()["idea_id"]
        for words in ("First words.", "Second words.")
    ]
    page.goto(f"{dashboard_base_url}/")
    needs = page.get_by_role("region", name="Today view").get_by_role("listitem")
    card = needs.filter(has_text=re.compile("several texts"))
    card.get_by_role("button", name=re.compile("^Look")).click()

    offers = page.get_by_role("region", name="Join ideas")
    offer = offers.get_by_role("listitem").filter(has_text=f"ideas are called {topic}")
    expect(offer).to_contain_text("First words.")
    note = page.get_by_role("region", name="Undo", exact=True)
    rows = page.get_by_role("region", name="Ideas list").locator(".idea-row")
    row = rows.filter(has_text=topic)
    joined = row.filter(has_text="2 texts")

    offer.get_by_role("button", name=f"Join: {topic}").click()
    expect(note).to_contain_text(f"{topic} is one campaign of 2 texts")
    expect(row).to_have_count(1)
    expect(joined).to_have_count(1)
    expect(offer).to_have_count(0)
    page.keyboard.press("z")
    expect(row).to_have_count(2)

    offer.get_by_role("button", name=f"Not now: {topic}").click()
    expect(offer).to_have_count(0)
    note.get_by_role("button", name="Undo").click()
    offer.get_by_role("button", name=f"Join: {topic}").click()
    expect(joined).to_have_count(1)

    open_idea(page, topic)
    page.get_by_role(
        "button", name=re.compile(rf"^Take {topic} .* out of its campaign")
    ).first.click()
    expect(note).to_contain_text(f"{topic} left its campaign")
    page.get_by_role("button", name="Back to all ideas").click()
    expect(row).to_have_count(2)
    expect(joined).to_have_count(0)
    expect(offer).to_have_count(0)  # leaving is an answer: no offer again
    found = page.request.get(f"{dashboard_base_url}/api/campaigns").json()
    assert [len(c["ideas"]) for c in found["campaigns"] if c["name"] == topic] == [1]
    assert len(ids) == 2
