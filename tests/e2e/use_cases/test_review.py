"""Use-case: the Review page, one idea at a time (M36S1), with its keys.

Every draft of the idea stands side by side and starts as "will be approved".
A number drops one, Enter takes the step, z takes it back. A failed check is
left out of Enter; an edit is saved in place and can be undone.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def _idea(page: Page, base: str, topic: str, platforms: list[str]) -> str:
    idea_id = page.request.post(
        f"{base}/api/ideas",
        data={"topic": topic, "content": "A body.", "platforms": platforms},
    ).json()["idea_id"]
    for platform in platforms:
        page.request.post(f"{base}/api/ideas/{idea_id}/platforms/{platform}/draft")
    return idea_id


@pytest.fixture(autouse=True)
def bluesky_on(page: Page, dashboard_base_url: str) -> Iterator[None]:
    """Review asks only about platforms that are on; the default is Mastodon."""
    url = f"{dashboard_base_url}/api/connections/bluesky/switch"
    assert page.request.post(url, data={"on": True}).ok
    yield
    assert page.request.post(url, data={"on": False}).ok


def _open_review(page: Page, base: str, topic: str):
    """Open the Review page on one idea, from its row in the Ideas list."""
    page.goto(f"{base}/")
    page.get_by_role("button", name=f"Review the drafts for idea {topic}").click()
    return page.get_by_role("region", name="Review view")


def _states(page: Page, base: str, topic: str) -> dict[str, str]:
    rows = page.request.get(f"{base}/api/contents?q={topic}&latest_only=true").json()
    return {row["platform"]: row["state"] for row in rows}


def test_drop_one_approve_the_rest_and_undo(page: Page, dashboard_base_url: str):
    topic = "E2E review keys"
    _idea(page, dashboard_base_url, topic, ["bluesky", "mastodon"])
    view = _open_review(page, dashboard_base_url, topic)
    group = view.get_by_role("region", name=f"Drafts for {topic}")
    cards = group.locator(".review-card")
    expect(cards).to_have_count(2)
    expect(cards.first).to_be_focused()
    expect(group.get_by_role("button", name="Approve 2 (Enter)")).to_be_visible()

    page.keyboard.press("j")
    expect(cards.nth(1)).to_be_focused()
    page.keyboard.press("1")
    expect(cards.first).to_contain_text("Will be dropped")
    dropped = "mastodon" if "Mastodon" in cards.first.inner_text() else "bluesky"
    kept = "bluesky" if dropped == "mastodon" else "mastodon"
    expect(
        group.get_by_role("button", name="Approve 1, drop 1 (Enter)")
    ).to_be_visible()
    page.keyboard.press("Enter")

    note = view.get_by_role("status")
    expect(note).to_contain_text(f"{topic}: 1 approved, 1 dropped")
    expect(group).to_have_count(0)  # the next idea, or the end of the list
    states = _states(page, dashboard_base_url, topic)
    assert states[dropped] == "archived"
    assert states[kept] in ("approved", "eligible")

    page.keyboard.press("z")
    expect(note).to_contain_text(f"{topic}: 2 texts back in review")
    expect(cards).to_have_count(2)
    expect(cards.first).to_contain_text("Will be dropped")  # the choice is kept
    assert set(_states(page, dashboard_base_url, topic).values()) == {"draft"}


def test_a_failed_check_waits_for_a_choice(page: Page, dashboard_base_url: str):
    topic = "E2E review failing"
    idea_id = _idea(page, dashboard_base_url, topic, ["bluesky", "mastodon"])
    page.request.put(
        f"{dashboard_base_url}/api/contents/{idea_id}/mastodon",
        data={"body": "Ask @nobody.we.know about it."},
    )
    view = _open_review(page, dashboard_base_url, topic)
    group = view.get_by_role("region", name=f"Drafts for {topic}")
    failing = group.locator('.review-card[data-choice="later"]')
    expect(failing).to_have_count(1)
    expect(failing).to_contain_text("A mention is not official")
    group.get_by_role("button", name="Approve 1, leave 1 (Enter)").click()
    expect(view.get_by_role("status")).to_contain_text("1 approved, 1 left for later")
    states = _states(page, dashboard_base_url, topic)
    assert states["mastodon"] == "draft"

    view = _open_review(page, dashboard_base_url, topic)
    group.get_by_role(
        "button", name=f"Approve the Mastodon draft for {topic} anyway"
    ).click()
    # Focus went back to the card, so Enter takes the step.
    expect(group.locator(".review-card")).to_be_focused()
    page.keyboard.press("Enter")
    expect(view.get_by_role("status")).to_contain_text("1 approved")
    assert _states(page, dashboard_base_url, topic)["mastodon"] != "draft"


def test_edit_in_place_and_take_it_back(page: Page, dashboard_base_url: str):
    topic = "E2E review edit"
    _idea(page, dashboard_base_url, topic, ["mastodon"])
    view = _open_review(page, dashboard_base_url, topic)
    card = view.locator(".review-card")
    expect(card).to_be_focused()

    page.keyboard.press("e")
    area = view.get_by_role("textbox", name=f"Text of the Mastodon draft for {topic}")
    expect(area).to_be_focused()
    area.fill("Better words.")
    page.keyboard.press("Control+Enter")
    expect(card.locator(".draft-body").first).to_have_text("Better words.")
    expect(card).to_contain_text("Will be approved")

    page.keyboard.press("z")
    expect(card.locator(".draft-body").first).to_have_text("A body")
