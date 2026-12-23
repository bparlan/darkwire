"""Use-case: reversible actions happen at once and can be taken back (M37S2)."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import idea_part, open_idea

pytestmark = pytest.mark.e2e


def _idea(page: Page, base: str, topic: str) -> str:
    idea_id = page.request.post(
        f"{base}/api/ideas",
        data={"topic": topic, "content": "A body.", "platforms": ["mastodon"]},
    ).json()["idea_id"]
    page.request.post(f"{base}/api/ideas/{idea_id}/platforms/mastodon/draft")
    return idea_id


def _open(page: Page, base: str, topic: str, idea_id: str):
    page.goto(f"{base}/#ideas")
    open_idea(page, topic)
    return page.locator(f"#idea-detail-{idea_id}")


def test_pause_and_archive_are_undone_by_button_and_key(
    page: Page, dashboard_base_url: str
) -> None:
    topic = "E2E undo idea"
    base = dashboard_base_url
    idea_id = _idea(page, base, topic)
    detail = _open(page, base, topic, idea_id)
    note = page.get_by_role("region", name="Undo", exact=True)
    undo = note.get_by_role("button", name="Undo")
    expect(note).to_be_hidden()

    detail.get_by_role("button", name=re.compile("^Pause idea")).click()
    expect(note).to_contain_text(f"{topic} paused")
    expect(
        detail.get_by_role("button", name=re.compile("^Resume idea"))
    ).to_be_visible()
    undo.click()
    expect(note).to_contain_text(f"Undone: {topic} paused")
    expect(undo).to_be_hidden()
    expect(detail.get_by_role("button", name=re.compile("^Pause idea"))).to_be_visible()

    row = page.get_by_role("button", name=f"Open {topic}", exact=True)
    detail.get_by_role("button", name=f"Archive idea {topic}").click()
    expect(note).to_contain_text(f"{topic} archived")
    expect(row).to_have_count(0)
    page.keyboard.press("z")
    expect(row).to_be_visible()
    note.get_by_role("button", name="Close the note").click()
    expect(note).to_be_hidden()


def test_an_approval_goes_back_to_review(page: Page, dashboard_base_url: str) -> None:
    topic = "E2E undo approve"
    base = dashboard_base_url
    idea_id = _idea(page, base, topic)
    _open(page, base, topic, idea_id)
    detail = idea_part(page, topic, "Drafts")
    detail.get_by_role("button", name=re.compile("^Approve v1")).click()
    note = page.get_by_role("region", name="Undo", exact=True)
    expect(note).to_contain_text(f"{topic} on Mastodon approved")
    note.get_by_role("button", name="Undo").click()
    expect(detail.get_by_role("button", name=re.compile("^Approve v1"))).to_be_visible()
    rows = page.request.get(f"{base}/api/contents?q={topic}").json()
    assert [row["state"] for row in rows] == ["draft"]
