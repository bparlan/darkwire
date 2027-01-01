"""Use-case: another text under the same idea, and the "?" beside a title (M50)."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from .nav import open_idea, open_view

pytestmark = pytest.mark.e2e


def test_add_a_text_to_an_idea(page: Page, dashboard_base_url: str) -> None:
    topic = "E2E two texts"
    page.request.post(
        f"{dashboard_base_url}/api/ideas",
        data={"topic": topic, "content": "First words.", "platforms": ["mastodon"]},
    )
    page.goto(f"{dashboard_base_url}/#ideas")
    idea = open_idea(page, topic)
    idea.get_by_role("button", name=f"Add a text to {topic}").click()
    dialog = page.get_by_role("dialog", name=f"Text 2 for {topic}")
    dialog.get_by_role("button", name="Add text").click()
    expect(dialog).to_contain_text("Write a text first.")
    dialog.get_by_role("textbox", name="Text").fill("Başka sözler.")
    dialog.get_by_role("button", name="Add text").click()

    expect(dialog).to_be_hidden()
    expect(idea.get_by_role("region", name="Text 1")).to_contain_text("First words.")
    expect(idea.get_by_role("region", name="Text 2")).to_contain_text("Başka sözler.")


def test_a_pages_text_is_behind_the_question_mark(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(dashboard_base_url)
    open_view(page, "Categories")
    view = page.get_by_role("region", name="Categories view")
    text = view.get_by_text("How often ideas of one kind post.")
    expect(text).to_be_hidden()
    about = view.get_by_role("button", name="About Categories")
    about.hover()
    expect(page.locator("#help-line")).to_contain_text("How often ideas")
    about.click()
    expect(text).to_be_visible()
    about.click()
    expect(text).to_be_hidden()
