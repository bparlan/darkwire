"""Use-case: Results says what worked; the technical tables are under Details."""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e


def _row(posts: int, measured: int, reactions: int, **more: Any) -> dict[str, Any]:
    rate = round(reactions / measured, 1) if measured else None
    views = 40 if measured else None
    numbers = {"posts": posts, "measured": measured, "reactions": reactions}
    return {**numbers, "views": views, "per_post": rate, **more}


ANSWER = {
    "days": 30,
    "posts": 3,
    "measured": 2,
    "reactions": 5,
    "views": 40,
    "best": [
        {
            "platform": "mastodon",
            "url": "https://m.example/1",
            "text": "Words that worked.",
            "posted_at": "2026-12-20T10:00:00+00:00",
            "likes": 4,
            "reposts": None,
            "replies": 1,
            "quotes": 0,
            "views": 40,
        }
    ],
    "platforms": [
        _row(2, 2, 5, platform="mastodon"),
        _row(1, 0, 0, platform="linkedin"),
    ],
    "ideas": [_row(3, 2, 5, idea_id="abc", topic="Grass")],
    "sources": [{"platform": "x", "at": None, "errors": ["refused"]}],
}


def test_what_worked_comes_first(page: Page, dashboard_base_url: str) -> None:
    page.route("**/api/results?*", lambda route: route.fulfill(json=ANSWER))
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Results")
    view = page.get_by_role("region", name="Results view")

    expect(view.locator("#results-summary")).to_have_text(
        "3 posts in the last 30 days, numbers read for 2 of them: "
        "5 reactions, 40 views."
    )
    expect(view.locator("#results-note")).to_contain_text("incomplete for X")
    best = view.get_by_role("list", name="Best posts").get_by_role("listitem")
    expect(best).to_contain_text("4 likes · 1 reply · 40 views")
    expect(best).to_contain_text("Words that worked.")
    rows = view.get_by_role("table", name="Results by platform").locator("tbody tr")
    expect(rows.nth(0)).to_contain_text("2.5")
    expect(rows.nth(1).locator("td")).to_have_text(["1", "—", "—", "—"])
    ideas = view.get_by_role("table", name="Results by idea")
    ideas.get_by_role("link", name="Grass").click()
    expect(page.get_by_role("region", name="Ideas view")).to_be_visible()


def test_details_hold_every_table(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/#stats")  # its former address
    view = page.get_by_role("region", name="Results view")
    expect(view).to_be_visible()
    expect(view.locator("#results-summary")).to_contain_text("in the last 30 days")
    platforms = view.get_by_role("table", name="Platform statistics")
    expect(platforms).to_be_hidden()

    view.get_by_text("Details:").click()
    summary = view.locator("#stats-summary")
    expect(summary).to_have_text(re.compile(r"^Last 30 days \("))
    expect(platforms.locator("tbody tr")).to_have_count(9)
    expect(
        platforms.get_by_role("rowheader", name=re.compile("^Mastodon"))
    ).to_be_visible()
    expect(view.get_by_role("table", name="Engagement per post")).to_be_attached()
    expect(view.get_by_role("table", name="Recurring overdue")).to_be_visible()
    daily = view.get_by_role("table", name="Posts per day")
    expect(daily.locator("tbody tr")).to_have_count(30)

    view.get_by_label("Period").select_option("7")
    expect(summary).to_have_text(re.compile(r"^Last 7 days \("))
    expect(daily.locator("tbody tr")).to_have_count(7)
