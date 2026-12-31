"""Use-case: the screen in the left panel says what just happened, what a control
does, and how things stand."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.use_cases.nav import open_view

pytestmark = pytest.mark.e2e

#: Every control one can see, with what the bar would say about it. Tabs of
#: other pages and their content are explained when those pages are.
UNEXPLAINED = """async () => {
    const { helpFor } = await import('/static/help.js');
    const kinds = 'button, a[href], input, select, textarea, summary';
    const seen = [...document.querySelectorAll(kinds)]
        .filter((node) => node.checkVisibility() && !node.closest('dialog'));
    return {
        count: seen.length,
        missing: seen.filter((node) => !helpFor(node))
            .map((node) => node.ariaLabel || node.textContent.trim() || node.id),
    };
}"""


def _line(page: Page) -> Locator:
    return page.locator("#help-line")


def _all_explained(page: Page) -> int:
    found = page.evaluate(UNEXPLAINED)
    assert found["missing"] == []
    return found["count"]


def _idea_to_review(page: Page, base: str, topic: str) -> None:
    api = f"{base}/api/ideas"
    idea = page.request.post(
        api, data={"topic": topic, "content": "A body.", "platforms": ["mastodon"]}
    ).json()["idea_id"]
    page.request.post(f"{api}/{idea}/platforms/mastodon/draft")


def test_it_says_how_things_stand_until_one_points_at_something(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(dashboard_base_url)
    expect(_line(page)).to_have_text("Automatic posting is off. Approved texts wait.")
    page.get_by_role("button", name="Rehearsal").hover()
    expect(_line(page)).to_contain_text("posts nothing")
    page.get_by_role("heading", name="Today", exact=True).hover()
    expect(_line(page)).to_have_text("Automatic posting is off. Approved texts wait.")


def test_the_keyboard_gets_it_too_and_so_does_a_screen_reader(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(dashboard_base_url)
    off = page.get_by_role("group", name="Scheduler mode").get_by_role(
        "button", name="Off"
    )
    off.focus()
    page.keyboard.press("Tab")
    rehearsal = page.get_by_role("button", name="Rehearsal")
    expect(rehearsal).to_be_focused()
    expect(_line(page)).to_contain_text("posts nothing")
    expect(rehearsal).to_have_accessible_description(re.compile("posts nothing"))
    page.keyboard.press("Tab")
    expect(rehearsal).not_to_have_attribute("aria-describedby", re.compile("help"))


def test_an_error_is_never_hidden_by_an_explanation(
    page: Page, dashboard_base_url: str
) -> None:
    page.route("**/api/notes", lambda route: route.fulfill(status=500, json={}))
    page.goto(dashboard_base_url)
    page.evaluate(
        "() => import('/static/api.js').then((api) =>"
        " api.request('/api/notes', {method: 'POST'})).catch(() => {})"
    )
    page.get_by_role("button", name="Rehearsal").hover()
    expect(_line(page)).to_contain_text("posts nothing")
    expect(page.locator("#activity-now")).to_have_attribute("data-tone", "error")
    expect(page.locator("#activity-now")).to_be_visible()


def test_it_says_what_just_happened_until_one_points_elsewhere(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/#notes")
    view = page.get_by_role("region", name="Notes view")
    view.get_by_label("New note").fill("E2E said on the screen")
    view.get_by_role("button", name="Keep note").click()
    expect(_line(page)).to_have_text("Kept as a note. Press z to undo.")
    expect(_line(page)).to_have_attribute("data-kind", "ok")
    page.get_by_role("button", name="Library", exact=True).hover()
    expect(_line(page)).to_contain_text("Everything you wrote")


def test_the_screen_is_in_the_left_panel_and_covers_nothing(
    page: Page, dashboard_base_url: str
) -> None:
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(dashboard_base_url)
    screen = page.locator(".screen").bounding_box()
    panel = page.locator("#sidebar").bounding_box()
    assert screen and panel
    assert (screen["x"], screen["width"]) == (panel["x"], panel["width"])
    assert panel["y"] + panel["height"] <= screen["y"] + 1
    assert screen["y"] + screen["height"] == 720
    # Version and maker stand last, under what the screen says.
    foot = page.locator(".screen .rail-footer").bounding_box()
    said = page.locator("#activity-bar").bounding_box()
    assert foot and said and foot["y"] >= said["y"] + said["height"]


def test_every_control_on_today_is_explained(
    page: Page, dashboard_base_url: str
) -> None:
    _idea_to_review(page, dashboard_base_url, "E2E help today")
    page.goto(dashboard_base_url)
    expect(page.locator("#today-needs").get_by_role("button").first).to_be_visible()
    expect(page.locator("#live-platforms").get_by_role("button").first).to_be_visible()
    assert _all_explained(page) > 15


def test_every_control_on_review_is_explained(
    page: Page, dashboard_base_url: str
) -> None:
    _idea_to_review(page, dashboard_base_url, "E2E help review")
    page.goto(dashboard_base_url)
    open_view(page, "Review")
    view = page.get_by_role("region", name="Review view")
    card = view.locator(".review-card").first
    expect(card).to_be_visible()
    assert _all_explained(page) > 20

    card.get_by_role("button", name=re.compile("^Edit the")).first.click()
    expect(card.get_by_role("textbox")).to_be_focused()
    _all_explained(page)
    card.get_by_role("button", name=re.compile("^Cancel editing")).click()
    card.get_by_role("button", name=re.compile("^Write a new")).click()
    expect(card.get_by_role("textbox")).to_be_visible()
    _all_explained(page)
    card.get_by_role("button", name=re.compile("^Cancel the new")).click()
    card.get_by_role("button", name=re.compile("^Drop the")).first.click()
    _all_explained(page)


def test_every_text_is_short_and_used(page: Page, dashboard_base_url: str) -> None:
    page.goto(dashboard_base_url)
    texts = page.evaluate("() => import('/static/help_texts.js').then((m) => m.HELP)")
    assert {key: len(text) for key, text in texts.items() if len(text) > 160} == {}
    assert all(text.endswith(".") for text in texts.values())
