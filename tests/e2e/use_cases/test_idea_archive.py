"""Use-case: an idea is archived, never deleted (P3.3, plan D9).

Archive asks first, removes the idea from the list, and the Archived filter
shows it again with Unarchive.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

TOPIC = "E2E idea archive"


def test_archive_hides_the_idea_and_the_archived_filter_brings_it_back(
    page: Page, dashboard_base_url: str
) -> None:
    idea_id = page.request.post(
        f"{dashboard_base_url}/api/ideas",
        data={"topic": TOPIC, "content": "A body.", "platforms": ["bluesky"]},
    ).json()["idea_id"]
    ideas = page.get_by_role("region", name="Ideas list")
    toggle = ideas.get_by_role("button", name=f"Toggle details for {TOPIC}", exact=True)

    page.goto(f"{dashboard_base_url}/#ideas")
    page.locator("#ideas-status").select_option("")
    page.get_by_role("button", name="Apply filters").click()
    toggle.click()
    detail = page.locator(f"#idea-detail-{idea_id}")
    detail.get_by_role("button", name=f"Archive idea {TOPIC}").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("drafts and posting history are kept")
    dialog.get_by_role("button", name="Archive idea").click()
    expect(toggle).to_have_count(0)

    page.locator("#ideas-status").select_option("archived")
    page.get_by_role("button", name="Apply filters").click()
    toggle.click()
    detail.get_by_role("button", name=f"Unarchive idea {TOPIC}").click()
    expect(toggle).to_have_count(0)  # it left the archived view

    page.locator("#ideas-status").select_option("")
    page.get_by_role("button", name="Apply filters").click()
    expect(toggle).to_be_visible()
