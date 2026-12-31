"""Use-case: the screen in the left panel says what just happened, what a control
does, and how things stand."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.use_cases.nav import PAGE_OF, idea_part, open_idea, open_view

pytestmark = pytest.mark.e2e

#: Every control one can see, with what the screen would say about it: those of
#: the page, or those of the dialog that is open.
UNEXPLAINED = """async () => {
    const { helpFor } = await import('/static/help.js');
    const kinds = 'button, a[href], input, select, textarea, summary';
    const root = document.querySelector('dialog[open]') || document;
    const folds = root.querySelectorAll('main details, dialog details');
    for (const fold of folds) fold.open = true;
    const seen = [...root.querySelectorAll(kinds)]
        .filter((node) => node.checkVisibility());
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


@pytest.mark.parametrize("name", [name for name in PAGE_OF if name != "Overview"])
def test_every_control_of_every_page_is_explained(
    page: Page, dashboard_base_url: str, name: str
) -> None:
    _idea_to_review(page, dashboard_base_url, f"E2E help {name}")
    page.request.post(f"{dashboard_base_url}/api/notes", data={"text": "A note."})
    page.goto(dashboard_base_url)
    open_view(page, name)
    page.wait_for_load_state("networkidle")
    # The frame alone has more than ten.
    assert _all_explained(page) > 10


def test_every_control_of_one_idea_and_its_dialogs_is_explained(
    page: Page, dashboard_base_url: str
) -> None:
    topic = "E2E help one idea"
    _idea_to_review(page, dashboard_base_url, topic)
    page.goto(dashboard_base_url)
    open_view(page, "Ideas")
    open_idea(page, topic)
    for part in ("Drafts", "Schedule", "Results", "Text"):
        idea_part(page, topic, part)
        _all_explained(page)
    page.get_by_role("button", name=f"Edit idea {topic}").click()
    expect(page.locator("#idea-edit-dialog")).to_be_visible()
    assert _all_explained(page) > 10
    page.keyboard.press("Escape")
    page.locator("#rail-new-idea").click()
    page.locator("#quick-more").click()
    expect(page.locator("#topic-input")).to_be_visible()
    assert _all_explained(page) > 10


def test_the_screen_stays_readable_beside_a_dialog(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(dashboard_base_url)
    open_view(page, "Brand Ledger")
    page.locator("#open-brand-dialog").click()
    page.locator("#brand-hashtag").hover()
    expect(_line(page)).to_contain_text("has no account")
    clip = page.evaluate(
        "() => getComputedStyle(document.getElementById('brand-dialog'),"
        " '::backdrop').clipPath"
    )
    assert clip.startswith("polygon(")


def test_a_setting_is_explained_by_its_own_text(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/#settings")
    page.get_by_label("Gap on one platform", exact=True).hover()
    expect(_line(page)).to_have_text(
        "Minimum time between two posts on the same platform."
    )


#: Hover, then note every frame: how much is written, and what is in the page.
WRITING = """async (id) => {
    const line = document.getElementById('help-line');
    const before = line.textContent;
    const frames = [];
    document.getElementById(id).dispatchEvent(
        new PointerEvent('pointerover', { bubbles: true, pointerType: 'mouse' }));
    const begun = performance.now();
    while (performance.now() - begun < 1000) {
        const rest = line.querySelector('.help-rest')?.textContent.length || 0;
        frames.push({ at: performance.now() - begun, rest, text: line.textContent });
        if (!rest) break;
        await new Promise(requestAnimationFrame);
    }
    return { before, frames };
}"""


def test_a_text_is_written_fast_from_left_to_right(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(dashboard_base_url)
    expect(_line(page)).to_have_text("Automatic posting is off. Approved texts wait.")
    expect(page.locator(".help-rest")).to_have_count(0)
    frames = page.evaluate(WRITING, "rail-new-idea")["frames"]
    rests = [frame["rest"] for frame in frames]
    assert len(frames) > 3
    assert rests == sorted(rests, reverse=True)
    assert rests[-1] == 0
    # A screen reader has the whole text from the first frame on.
    assert {frame["text"] for frame in frames} == {_line(page).text_content()}


def test_no_writing_for_who_wants_no_motion(
    page: Page, dashboard_base_url: str
) -> None:
    page.emulate_media(reduced_motion="reduce")
    page.goto(dashboard_base_url)
    expect(_line(page)).to_have_text("Automatic posting is off. Approved texts wait.")
    assert len(page.evaluate(WRITING, "rail-new-idea")["frames"]) == 1


@pytest.mark.parametrize("height", [900, 700])
def test_every_text_fits_the_screen(
    page: Page, dashboard_base_url: str, height: int
) -> None:
    page.set_viewport_size({"width": 1280, "height": height})
    page.goto(dashboard_base_url)
    cut = page.evaluate(
        """async () => {
            const { HELP } = await import('/static/help_texts.js');
            const line = document.getElementById('help-line');
            return Object.keys(HELP).filter((key) => {
                line.textContent = HELP[key];
                return line.scrollHeight > line.clientHeight + 2;
            });
        }"""
    )
    assert cut == []


def test_a_page_moving_under_a_still_mouse_keeps_what_was_said(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(dashboard_base_url)
    page.get_by_role("button", name="Rehearsal").hover()
    expect(_line(page)).to_contain_text("posts nothing")
    page.evaluate("() => import('/static/help.js').then((m) => m.tell('Saved.'))")
    page.evaluate("() => { document.getElementById('today-needs').before('x'); }")
    page.evaluate(
        "() => { const one = document.querySelector('[data-scheduler-mode]');"
        " one.parentElement.prepend(one.parentElement.lastElementChild); }"
    )
    page.wait_for_timeout(400)
    expect(_line(page)).to_have_text("Saved.")
