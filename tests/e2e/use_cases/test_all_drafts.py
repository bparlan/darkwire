"""Use-case: All drafts asks about a draft's last post when its row is opened."""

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
