"""Use-case: Today says what to do, and the panel says the same (M37S1)."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_an_idea_to_review_is_a_card_that_opens_review(
    page: Page, dashboard_base_url: str
) -> None:
    api = f"{dashboard_base_url}/api"
    idea = page.request.post(
        f"{api}/ideas",
        data={"topic": "E2E today", "content": "A body.", "platforms": ["mastodon"]},
    ).json()["idea_id"]
    page.request.post(f"{api}/ideas/{idea}/platforms/mastodon/draft")

    page.goto(f"{dashboard_base_url}/")
    view = page.get_by_role("region", name="Today view")
    needs = view.get_by_role("region", name="Needs you")
    card = needs.get_by_role("listitem").filter(has_text=re.compile("ideas? to review"))
    expect(card).to_have_count(1)
    panel = page.get_by_role("list", name="Needs you").first
    expect(panel).to_contain_text(re.compile("ideas? to review"))
    expect(view.get_by_text(re.compile("The scheduler does nothing"))).to_be_visible()
    expect(view.get_by_role("region", name="Next posts")).to_contain_text(
        re.compile("Nothing approved is due|would go out"), timeout=15000
    )
    expect(
        view.get_by_role("region", name="Posted in the last 24 hours")
    ).to_be_visible()

    card.get_by_role("button", name=re.compile("^Review:")).click()
    expect(page.get_by_role("region", name="Review view")).to_be_visible()
    expect(page).to_have_url(re.compile("#review$"))


def test_nothing_to_do_says_so(page: Page, dashboard_base_url: str) -> None:
    def quiet(route) -> None:
        data = route.fetch().json()
        data |= {"needs": [], "quiet_until": "2027-01-08T16:00:00+00:00"}
        route.fulfill(json=data)

    page.route("**/api/rail", quiet)
    page.goto(f"{dashboard_base_url}/")
    said = re.compile(r"All set until .*08 Jan")
    expect(page.locator("#today-needs")).to_have_text(said)
    expect(page.locator("#live-needs")).to_have_text(said)
