"""Use-case: edit an existing idea, insert a brand token, then redraft.

The Edit idea dialog changes topic and base content; its brand picker
inserts ``{{brand:key}}`` at the cursor. Saving keeps the drafts and offers
a redraft of each platform written from the old text.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

TOPIC = "E2E idea edit"
BRAND = "e2eeditbrand"


def test_edit_an_idea_insert_a_brand_and_redraft(
    page: Page, dashboard_base_url: str
) -> None:
    api = dashboard_base_url
    page.request.post(
        f"{api}/api/brands", data={"key": BRAND, "display_name": "Edit Co"}
    )
    idea_id = page.request.post(
        f"{api}/api/ideas",
        data={"topic": TOPIC, "content": "Old words.", "platforms": ["mastodon"]},
    ).json()["idea_id"]
    page.request.post(f"{api}/api/ideas/{idea_id}/preview", data={})  # one draft

    page.goto(f"{api}/#ideas")
    page.locator("#ideas-status").select_option("")
    page.get_by_role("button", name="Apply filters").click()
    page.get_by_role("region", name="Ideas list").get_by_role(
        "button", name=f"Toggle details for {TOPIC}", exact=True
    ).click()
    detail = page.locator(f"#idea-detail-{idea_id}")
    detail.get_by_role("button", name=f"Edit idea {TOPIC}").click()

    dialog = page.locator("#idea-edit-dialog")
    expect(dialog).to_be_visible()
    content = dialog.get_by_label("Base content", exact=True)
    content.fill("New words with ")
    dialog.get_by_label("Insert brand into base content").select_option(BRAND)
    expect(content).to_have_value(f"New words with {{{{brand:{BRAND}}}}}")
    expect(dialog.get_by_role("status").first).to_contain_text("Edit Co")

    dialog.get_by_role("button", name="Save idea").click()
    confirm = page.get_by_role("dialog", name="Redraft from the new text?")
    expect(confirm).to_be_visible()
    with page.expect_response("**/api/texts/write"):
        confirm.get_by_role("button", name="Redraft 1").click()

    detail = page.locator(f"#idea-detail-{idea_id}")
    expect(detail).to_contain_text("New words with")
    drafts = page.request.get(f"{api}/api/contents/{idea_id}/mastodon/variants").json()
    assert "New words with" in drafts[0]["body"]
    assert f"{{{{brand:{BRAND}}}}}" not in drafts[0]["body"]  # resolved
