"""Use-case: the Library, one row per campaign (M38S2).

A joined campaign is one row and one page. Rows filter while typing; ticked
rows change together, and every change is undone from the note.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import idea_part, open_idea

pytestmark = pytest.mark.e2e


def _ideas(page: Page, base: str, *topics: str) -> list[str]:
    return [
        page.request.post(
            f"{base}/api/ideas",
            data={"topic": topic, "content": f"{n} words.", "platforms": ["mastodon"]},
        ).json()["idea_id"]
        for n, topic in enumerate(topics, start=1)
    ]


def _targets(page: Page, base: str, ids: list[str]) -> list[list[str]]:
    rows = {row["id"]: row for row in page.request.get(f"{base}/api/ideas").json()}
    return [rows[idea_id]["platforms"] for idea_id in ids]


def test_a_campaign_is_one_row_and_one_page(
    page: Page, dashboard_base_url: str
) -> None:
    base, topic = dashboard_base_url, "E2E library campaign"
    ids = _ideas(page, base, topic, topic)
    page.request.post(f"{base}/api/campaigns/join", data={"idea_ids": ids})
    page.request.post(f"{base}/api/ideas/{ids[0]}/platforms/mastodon/draft")
    at = "2099-05-04T10:00:00+00:00"
    pick = {"at": at, "platform": "mastodon", "idea_id": ids[1], "excerpt": "Soon."}
    page.route("**/api/forecast*", lambda route: route.fulfill(json={"picks": [pick]}))

    page.goto(f"{base}/#ideas")
    row = page.locator(".idea-row").filter(has_text=topic)
    expect(row).to_have_count(1)
    expect(row).to_contain_text("2 texts")
    expect(row.get_by_title(re.compile("^Next: Mastodon"))).to_be_visible()

    # One mark speaks for both texts, and its undo too.
    row.get_by_role("button", name=re.compile("^Bluesky: not targeted")).click()
    expect(
        row.get_by_role("button", name=re.compile("^Bluesky: targeted"))
    ).to_be_visible()
    assert _targets(page, base, ids) == [["mastodon", "bluesky"]] * 2
    page.keyboard.press("z")
    expect(
        row.get_by_role("button", name=re.compile("^Bluesky: not targeted"))
    ).to_be_visible()

    detail = open_idea(page, topic)
    expect(page).to_have_url(re.compile(r"#ideas/.+"))
    expect(detail.locator(".campaign-text")).to_have_count(2)
    expect(idea_part(page, topic, "Drafts").locator(".content-card")).to_have_count(1)
    expect(idea_part(page, topic, "Schedule")).to_contain_text("Soon.")
    expect(idea_part(page, topic, "Results")).to_contain_text("Never posted yet.")

    detail.get_by_role("button", name=f"Pause the campaign {topic}").click()
    expect(
        detail.get_by_role("button", name=f"Resume the campaign {topic}")
    ).to_be_visible()
    page.reload()
    expect(detail.get_by_role("heading", name=topic)).to_be_visible()
    page.keyboard.press("Escape")
    expect(row.get_by_text("paused", exact=True)).to_be_visible()
    page.go_back()
    expect(detail.get_by_role("heading", name=topic)).to_be_visible()

    detail.get_by_role("button", name=f"Archive the campaign {topic}").click()
    expect(page.locator("#ideas-list")).to_be_visible()
    note = page.get_by_role("region", name="Undo", exact=True)
    expect(note).to_contain_text(f"{topic} archived")
    expect(row).to_have_count(0)
    page.keyboard.press("z")
    expect(row).to_have_count(1)


def test_filter_while_typing_and_change_several(
    page: Page, dashboard_base_url: str
) -> None:
    base = dashboard_base_url
    ids = _ideas(page, base, "E2E bulk one", "E2E bulk two")
    page.goto(f"{base}/#ideas")
    rows = page.locator(".idea-row")
    page.locator("#ideas-search").press_sequentially("e2e BULK")
    expect(rows).to_have_count(2)
    selected = page.get_by_role("region", name="Selected ideas")
    expect(selected).to_be_hidden()
    page.get_by_role("checkbox", name="Select all shown").check()
    expect(selected).to_contain_text("2 campaigns selected")

    selected.get_by_role("button", name="Change…").click()
    dialog = page.get_by_role("dialog", name="Change 2 campaigns")
    dialog.get_by_role("button", name="Change", exact=True).click()
    expect(dialog).to_contain_text("Nothing to change yet.")
    dialog.get_by_label("Category").select_option("SelfPromotion")
    dialog.get_by_label("Repeats").select_option("28")
    dialog.get_by_label("Nostr").select_option("add")
    dialog.get_by_label("Mastodon").select_option("remove")
    dialog.get_by_role("button", name="Change", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(rows.filter(has_text="Own work · every 4 weeks (own)")).to_have_count(2)
    assert _targets(page, base, ids) == [["nostr"]] * 2

    note = page.get_by_role("region", name="Undo", exact=True)
    expect(note).to_contain_text("2 campaigns changed")
    note.get_by_role("button", name="Undo").click()
    expect(rows.filter(has_text="One-shots · once")).to_have_count(2)
    assert _targets(page, base, ids) == [["mastodon"]] * 2

    # A row a filter hides is no longer selected, so it is not changed.
    page.locator("#ideas-search").fill("e2e bulk one")
    expect(rows).to_have_count(1)
    expect(selected).to_contain_text("E2E bulk one selected")
    selected.get_by_role("button", name="Archive").click()
    expect(rows).to_have_count(0)
    page.get_by_role("button", name="Show all ideas").click()
    expect(rows.filter(has_text="E2E bulk two")).to_have_count(1)
    page.locator("#ideas-status").select_option("archived")
    expect(rows.filter(has_text="E2E bulk one")).to_have_count(1)
