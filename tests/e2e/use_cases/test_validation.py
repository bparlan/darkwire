"""Use-case: client-side validation blocks empty submissions.

create-idea with a blank topic must show an inline error, focus the first
invalid field, and must NOT call /api/ideas. Guards the JS guard clause and
its wiring to the button.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_create_idea_requires_topic_and_content(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/#ideas")
    page.get_by_role("button", name="New idea", exact=True).click()

    create_requests: list[str] = []
    page.on(
        "request",
        lambda req: (
            create_requests.append(req.url)
            if req.method == "POST" and req.url.split("?")[0].endswith("/api/ideas")
            else None
        ),
    )
    create_region = page.get_by_role("region", name="Create idea form")
    # Content filled; the topic read from it is taken out again.
    create_region.get_by_label("Content", exact=True).fill("Some content")
    create_region.get_by_role("button", name="More…").click()
    create_region.get_by_label("Topic", exact=True).fill("")
    create_region.get_by_role("button", name="Create Idea button").click()

    expect(page.locator("#create-status")).to_have_text(
        "Please enter topic and content."
    )
    expect(create_region.get_by_label("Topic", exact=True)).to_be_focused()
    expect(page.locator("#action-dialog")).to_be_hidden()
    assert create_requests == [], (
        f"POST /api/ideas fired despite empty topic: {create_requests}"
    )
