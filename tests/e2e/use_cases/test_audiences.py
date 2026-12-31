"""Use-case: Setup → Audiences (M49S1): use, change, turn off, bring back."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from .nav import open_view

pytestmark = pytest.mark.e2e


def test_use_a_suggestion_change_it_and_bring_it_back(
    page: Page, dashboard_base_url: str
):
    page.goto(dashboard_base_url)
    open_view(page, "Audiences")
    view = page.get_by_role("region", name="Audiences view")
    card = view.get_by_role("region", name="Mastodon audience")
    status = view.get_by_role("status")
    box = card.get_by_role("textbox", name="Audience for Mastodon")
    expect(card).to_contain_text("Not in use. Suggested: a member of the community")
    suggestion = box.input_value()
    assert suggestion.startswith("Readers:")

    card.get_by_role("button", name="Use this audience for Mastodon").click()
    expect(status).to_have_text("New texts for Mastodon speak to this audience.")
    expect(card).to_contain_text("In use since")
    save = card.get_by_role("button", name="Save the Mastodon audience")
    expect(save).to_be_disabled()  # nothing to save yet

    box.fill("Readers: gardeners.")
    save.click()
    expect(card.get_by_text("Earlier versions (1)")).to_be_visible()

    card.get_by_role("button", name="Turn off the Mastodon audience").click()
    expect(status).to_have_text("Mastodon has no audience now.")
    expect(box).to_have_value(suggestion)
    card.get_by_text("Earlier versions (2)").click()
    card.get_by_role("listitem").filter(has_text="gardeners").get_by_role(
        "button"
    ).click()
    expect(box).to_have_value("Readers: gardeners.")

    page.reload()  # nothing was saved by bringing it back
    expect(card).to_contain_text("Not in use")
    rows = page.request.get(f"{dashboard_base_url}/api/audiences").json()["platforms"]
    assert all(row["text"] == "" for row in rows)


def test_platforms_that_are_off_wait_below(page: Page, dashboard_base_url: str):
    page.goto(f"{dashboard_base_url}/#audiences")
    view = page.get_by_role("region", name="Audiences view")
    lens = view.get_by_role("region", name="Lens audience")
    expect(view.get_by_text("Platforms you turned off")).to_be_visible()
    expect(lens).to_be_hidden()
    view.get_by_text("Platforms you turned off").click()
    expect(lens).to_be_visible()
    expect(view.get_by_text("The AI is off")).to_be_visible()
