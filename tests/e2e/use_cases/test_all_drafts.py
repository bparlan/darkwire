"""Use-case: All drafts has one row per idea, and its texts inside (M50S6)."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.use_cases.nav import open_view

pytestmark = pytest.mark.e2e


def test_opening_the_page_asks_one_question_and_a_row_one_more(
    page: Page, dashboard_base_url: str
) -> None:
    api = f"{dashboard_base_url}/api/ideas"
    for n in range(3):
        idea = page.request.post(
            api,
            data={"topic": f"E2E rows {n}", "content": "A.", "platforms": ["mastodon"]},
        ).json()["idea_id"]
        page.request.post(f"{api}/{idea}/platforms/mastodon/draft")

    asked: list[str] = []
    page.on(
        "request",
        lambda sent: (
            asked.append(sent.url)
            if re.search(r"/api/contents/[^/]+/publish$", sent.url)
            else None
        ),
    )
    page.goto(dashboard_base_url)
    open_view(page, "All drafts")
    view = page.get_by_role("region", name="All drafts view")
    rows = view.get_by_role("button", name=re.compile("^E2E rows"))
    expect(rows).to_have_count(3)
    page.wait_for_load_state("networkidle")
    assert asked == []

    with page.expect_response(re.compile("/publish$")):
        rows.first.click()
    assert len(asked) == 1


def _idea_with_texts(page: Page, base: str, topic: str, platforms: list[str]) -> str:
    api = f"{base}/api/ideas"
    idea = page.request.post(
        api, data={"topic": topic, "content": "One thought.", "platforms": platforms}
    ).json()["idea_id"]
    for platform in platforms:
        assert page.request.post(f"{api}/{idea}/platforms/{platform}/draft").ok
    return str(idea)


def test_an_idea_has_one_row_and_stays_open_after_an_approval(
    page: Page, dashboard_base_url: str
) -> None:
    topic = "E2E three platforms"
    _idea_with_texts(page, dashboard_base_url, topic, ["bluesky", "mastodon", "x"])
    page.goto(f"{dashboard_base_url}/#contents")
    view = page.get_by_role("region", name="All drafts view")
    row = view.locator(".content-row", has_text=topic)
    expect(row).to_have_count(1)
    expect(row).to_contain_text("3 draft")
    row.get_by_role("button", name=topic).click()

    texts = view.get_by_role("group", name=f"Texts of {topic}")
    expect(texts.get_by_role("button")).to_contain_text(["Mastodon", "X", "Bluesky"])
    texts.get_by_role("button", name=re.compile("^Bluesky")).click()
    view.get_by_role("button", name=re.compile("^Approve .* on bluesky$")).click()

    # The same text is still in front, and the next platform one press away.
    expect(row).to_contain_text("2 draft")
    expect(texts.get_by_role("button", name=re.compile("^Bluesky"))).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(
        view.get_by_role("button", name=re.compile("^Approve .* on bluesky$"))
    ).to_have_count(0)
    texts.get_by_role("button", name=re.compile("^Mastodon")).click()
    expect(
        view.get_by_role("button", name=re.compile("^Approve .* on mastodon$"))
    ).to_be_visible()

    row.get_by_role("button", name=topic).click()
    expect(texts).to_have_count(0)


def test_a_platform_mark_opens_its_text_and_a_filter_shows_only_its_own(
    page: Page, dashboard_base_url: str
) -> None:
    topic = "E2E press a mark"
    _idea_with_texts(page, dashboard_base_url, topic, ["bluesky", "mastodon"])
    page.goto(f"{dashboard_base_url}/#contents")
    view = page.get_by_role("region", name="All drafts view")
    row = view.locator(".content-row", has_text=topic)
    row.get_by_title("Bluesky: draft").click()
    front = view.locator('.draft-tab[aria-pressed="true"]')
    expect(front).to_contain_text("Bluesky")

    view.get_by_label("Platform", exact=True).select_option("mastodon")
    expect(row.locator(".draft-mark")).to_have_count(1)
    expect(front).to_contain_text("Mastodon")


def test_an_open_text_fits_on_a_phone(page: Page, dashboard_base_url: str) -> None:
    topic = "E2E on a phone"
    _idea_with_texts(page, dashboard_base_url, topic, ["bluesky", "mastodon"])
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{dashboard_base_url}/#contents")
    view = page.get_by_role("region", name="All drafts view")
    view.get_by_role("button", name=topic).click()
    expect(view.locator(".detail-body")).to_be_visible()
    hidden = view.locator(".table-wrap").evaluate("n => n.scrollWidth - n.clientWidth")
    assert hidden <= 1
