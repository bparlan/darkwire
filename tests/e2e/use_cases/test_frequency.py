"""Use-case: set how often an idea posts where it is written (M35).

New idea and Edit idea share one category and frequency row. An idea follows
its category until it gets its own frequency; changing a category on the
Settings page changes the ideas that follow it.
"""

from __future__ import annotations

import base64

import pytest
from playwright.sync_api import Locator, Page, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9"
    "awAAAABJRU5ErkJggg=="
)


def _new_idea(page: Page, base_url: str, topic: str) -> Locator:
    page.goto(f"{base_url}/#ideas")
    page.reload()  # the same address again does not load the page
    page.get_by_role("button", name="New idea", exact=True).click()
    form = page.get_by_role("region", name="Create idea form")
    form.get_by_label("Topic", exact=True).fill(topic)
    form.get_by_label("Content", exact=True).fill("A body.")
    # The categories are loaded when the dialog opens.
    expect(form.get_by_label("Category")).to_have_value("idea")
    return form


def _create(page: Page, form: Locator) -> dict:
    with page.expect_response(
        lambda r: r.url.endswith("/api/ideas") and r.request.method == "POST"
    ) as info:
        form.get_by_role("button", name="Create Idea button").click()
    assert info.value.ok, info.value.text()
    return info.value.json()


def _open_edit(page: Page, base_url: str, idea_id: str, topic: str) -> Locator:
    page.goto(f"{base_url}/#ideas")
    page.reload()  # the same address again does not load the page
    page.get_by_role("region", name="Ideas list").get_by_role(
        "button", name=f"Toggle details for {topic}", exact=True
    ).click()
    page.locator(f"#idea-detail-{idea_id}").get_by_role(
        "button", name=f"Edit idea {topic}"
    ).click()
    dialog = page.locator("#idea-edit-dialog")
    expect(dialog.get_by_label("Category")).not_to_have_value("")
    return dialog


def _idea(page: Page, base_url: str, idea_id: str) -> dict:
    rows = page.request.get(f"{base_url}/api/ideas?q={idea_id}").json()
    return next(row for row in rows if row["id"] == idea_id)


def test_a_new_idea_follows_its_category(page: Page, dashboard_base_url: str) -> None:
    topic = "E2E follows its category"
    form = _new_idea(page, dashboard_base_url, topic)
    form.get_by_label("Category").select_option("RefLink")
    # The category fills in its platforms and says what following it means.
    expect(form.get_by_role("checkbox", name="Mastodon", exact=True)).to_be_checked()
    expect(
        form.get_by_role("checkbox", name="LinkedIn", exact=True)
    ).not_to_be_checked()
    expect(form.get_by_label("Repeats")).to_have_value("follow")
    expect(form.get_by_label("Repeats")).to_contain_text(
        "As Referral links: every 4 weeks"
    )
    form.get_by_label("Link", exact=True).fill("https://example.com/ref")
    form.get_by_label("Hashtags").fill("#one two")
    form.get_by_label("Image").set_input_files(
        {"name": "dot.png", "mimeType": "image/png", "buffer": PNG}
    )
    created = _create(page, form)

    expect(page.locator("#idea-dialog")).to_be_hidden()
    stored = _idea(page, dashboard_base_url, created["idea_id"])
    assert stored["follows_category"] and stored["cooldown_hours"] == 672
    assert stored["link_url"] == "https://example.com/ref"
    assert stored["hashtags"] == ["#one", "#two"] and stored["media_id"]
    detail = page.locator(f"#idea-detail-{created['idea_id']}")
    expect(detail).to_contain_text("every 4 weeks (from its category)")

    # The next idea starts from an empty form.
    page.get_by_role("button", name="New idea", exact=True).click()
    expect(form.get_by_label("Topic", exact=True)).to_have_value("")
    expect(form.get_by_label("Category")).to_have_value("idea")


def test_a_one_shot_is_the_default_and_other_days_need_a_number(
    page: Page, dashboard_base_url: str
) -> None:
    form = _new_idea(page, dashboard_base_url, "E2E own days")
    expect(form.get_by_label("Repeats")).to_contain_text("As One-shots: once")
    form.get_by_role("checkbox", name="Nostr", exact=True).check()
    form.get_by_label("Repeats").select_option("custom")
    form.get_by_role("button", name="Create Idea button").click()
    expect(form).to_contain_text("Enter how many days between posts.")

    form.get_by_label("Every how many days").fill("10")
    form.get_by_label("Stop after (days)").fill("60")
    created = _create(page, form)
    assert (created["cooldown_hours"], created["lifetime_days"]) == (240, 60)
    assert created["kind"] == "recurring" and not created["follows_category"]


def test_edit_changes_frequency_platforms_and_link(
    page: Page, dashboard_base_url: str
) -> None:
    topic = "E2E edit everything"
    idea_id = page.request.post(
        f"{dashboard_base_url}/api/ideas",
        data={"topic": topic, "content": "B", "platforms": ["mastodon"]},
    ).json()["idea_id"]
    dialog = _open_edit(page, dashboard_base_url, idea_id, topic)
    expect(dialog.get_by_label("Repeats")).to_have_value("once")

    dialog.get_by_label("Category").select_option("SelfPromotion")
    dialog.get_by_label("Repeats").select_option("14")
    dialog.get_by_label("Link", exact=True).fill("https://example.com")
    dialog.get_by_role("checkbox", name="Nostr", exact=True).check()
    dialog.get_by_role("button", name="Save idea").click()

    expect(dialog).to_be_hidden()
    expect(page.locator(f"#idea-detail-{idea_id}")).to_contain_text(
        "every 2 weeks (its own)"
    )
    stored = _idea(page, dashboard_base_url, idea_id)
    assert stored["category"] == "SelfPromotion"
    assert set(stored["platforms"]) == {"mastodon", "nostr"}
    assert stored["link_url"] == "https://example.com"

    # Saving another field leaves the frequency alone.
    dialog = _open_edit(page, dashboard_base_url, idea_id, topic)
    dialog.get_by_label("Hashtags").fill("#one")
    with page.expect_request(
        lambda r: r.method == "PATCH" and r.url.endswith(idea_id)
    ) as sent:
        dialog.get_by_role("button", name="Save idea").click()
    assert "frequency" not in sent.value.post_data_json
    expect(dialog).to_be_hidden()

    dialog = _open_edit(page, dashboard_base_url, idea_id, topic)
    dialog.get_by_label("Repeats").select_option("follow")
    dialog.get_by_role("button", name="Save idea").click()
    expect(page.locator(f"#idea-detail-{idea_id}")).to_contain_text(
        "every 4 weeks (from its category)"
    )


def test_too_many_posts_for_a_platform_are_pointed_out(
    page: Page, dashboard_base_url: str
) -> None:
    form = _new_idea(page, dashboard_base_url, "E2E too often")
    form.get_by_role("checkbox", name="Mastodon", exact=True).check()
    page.route(
        "**/api/categories/fit?*",
        lambda route: route.fulfill(
            json={
                "fit": [
                    {"platform": "mastodon", "asked": 30, "allowed": 28, "over": True}
                ]
            }
        ),
    )
    form.get_by_label("Repeats").select_option("custom")
    form.get_by_label("Every how many days").fill("1")
    expect(form).to_contain_text(
        "Mastodon: 30 regular posts a week asked, 28 possible."
    )


def test_a_category_saved_in_settings_reaches_its_ideas(
    page: Page, dashboard_base_url: str
) -> None:
    api = f"{dashboard_base_url}/api"
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Settings")
    card = page.get_by_role("region", name="Categories")
    card.get_by_label("New category").fill("Events")
    card.get_by_role("button", name="Add", exact=True).click()
    expect(card.get_by_role("status")).to_contain_text("Added Events")
    idea_id = page.request.post(
        f"{api}/ideas",
        data={
            "topic": "E2E event",
            "content": "B",
            "platforms": ["x"],
            "category": "events",
        },
    ).json()["idea_id"]

    category = card.locator("details.category").filter(has_text="Events")
    category.locator("summary").click()
    category.get_by_label("Every how many days").fill("7")
    category.get_by_role("button", name="Save Events").click()
    expect(card.get_by_role("status")).to_contain_text("Saved Events")
    expect(category).to_contain_text("every week")
    assert _idea(page, dashboard_base_url, idea_id)["cooldown_hours"] == 168
    expect(card.get_by_role("table")).to_contain_text("left for one-shots")
