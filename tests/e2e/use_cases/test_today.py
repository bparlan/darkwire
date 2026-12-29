"""Use-case: Today says what to do, and the panel says the same (M37S1)."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, Route, expect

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


def test_going_live_never_says_nothing_is_due_before_it_knows(
    page: Page, dashboard_base_url: str
) -> None:
    """0.58.2: the times were still being worked out, and a post was due at once."""
    due = []

    def switched_on(route: Route) -> None:
        payload = route.fetch().json()
        payload.update(publish_enabled=True, safe_mode=False, next_posts=due)
        route.fulfill(json=payload)

    page.route("**/api/rail", switched_on)
    page.route("**/api/today*", lambda route: None)  # never answers
    dialog = page.get_by_role("dialog", name="Switch to live?")
    live = page.get_by_role("group", name="Scheduler mode").get_by_role(
        "button", name="Live"
    )
    page.goto(f"{dashboard_base_url}/")
    live.click()
    expect(dialog).to_contain_text("one may go out at once")

    due.append(
        {
            "at": "2027-01-04T07:00:00+00:00",
            "platform": "bluesky",
            "idea_id": "1",
            "idea_topic": "Workshops",
        }
    )
    page.reload()
    expect(page.get_by_role("region", name="Live status")).to_contain_text("Workshops")
    live.click()
    expect(dialog).to_contain_text("First: Workshops on Bluesky")


def test_the_mode_has_one_switch(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")
    switch = page.get_by_role("group", name="Scheduler mode")
    off = switch.get_by_role("button", name="Off")
    rehearsal = switch.get_by_role("button", name="Rehearsal")
    expect(off).to_have_attribute("aria-pressed", "true")
    try:
        rehearsal.click()
        expect(rehearsal).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_test_id("live-mode")).to_have_text("REHEARSAL")

        switch.get_by_role("button", name="Live").click()
        dialog = page.get_by_role("dialog", name="Switch to live?")
        expect(dialog).to_contain_text("Publishing is switched off in Settings")
        dialog.get_by_role("button", name="Cancel").click()
        expect(rehearsal).to_have_attribute("aria-pressed", "true")

        for tab in ("scheduler", "settings"):
            page.goto(f"{dashboard_base_url}/#{tab}")
            expect(switch).to_be_hidden()
            view = page.get_by_role("region", name=re.compile(f"^{tab} view", re.I))
            expect(view.get_by_text("REHEARSAL", exact=True)).to_be_visible()
            view.get_by_role("button", name="Change on Today").click()
            expect(switch).to_be_visible()
    finally:
        page.request.post(
            f"{dashboard_base_url}/api/schedule/mode", data={"mode": "off"}
        )


def test_a_next_post_is_paused_and_comes_back(
    page: Page, dashboard_base_url: str
) -> None:
    api = f"{dashboard_base_url}/api"
    topic = "E2E pause next"
    idea = page.request.post(
        f"{api}/ideas",
        data={"topic": topic, "content": "A body.", "platforms": ["mastodon"]},
    ).json()["idea_id"]
    page.request.post(f"{api}/ideas/{idea}/platforms/mastodon/draft")
    draft = page.request.get(f"{api}/contents?q={topic}").json()[0]
    page.request.post(f"{api}/contents/{draft['id']}/approve")

    def today(route) -> None:
        """The E2E server is signed out: its own forecast is always empty."""
        rows = page.request.get(f"{api}/contents?q={topic}").json()
        pick = {
            "at": "2027-01-04T09:00:00+00:00",
            "platform": "mastodon",
            "content_id": draft["id"],
            "idea_topic": topic,
            "excerpt": "A body.",
        }
        data = route.fetch().json()
        route.fulfill(json=data | {"next": [] if rows[0]["paused_at"] else [pick]})

    page.route("**/api/today*", today)
    page.goto(f"{dashboard_base_url}/")
    posts = page.get_by_role("region", name="Next posts")
    expect(posts).to_contain_text(topic)
    posts.get_by_role("listitem").hover()
    posts.get_by_role("button", name=f"Pause {topic} on Mastodon").click()
    expect(posts).not_to_contain_text(topic)
    page.keyboard.press("z")
    expect(posts).to_contain_text(topic)
