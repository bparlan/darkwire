"""Use-case: pages use a wide window, and nothing sticks out of a narrow one (M50S4)."""

from __future__ import annotations

import pytest
from playwright.sync_api import Locator, Page, expect

pytestmark = pytest.mark.e2e

VIEWS = (
    "today review suggestions ideas notes articles site contents topics brands week "
    "scheduler history results inbox platforms audiences categories settings"
).split()
STICKS_OUT = (
    "() => { const main = document.getElementById('main-content');"
    "return main.scrollWidth - main.clientWidth; }"
)


def _columns(items: Locator) -> int:
    """How many different left edges the items have."""
    lefts = items.evaluate_all(
        "nodes => nodes.filter(n => n.offsetParent)"
        ".map(n => Math.round(n.getBoundingClientRect().left))"
    )
    return len(set(lefts))


def test_settings_and_audiences_stand_side_by_side(
    page: Page, dashboard_base_url: str
) -> None:
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{dashboard_base_url}/#settings")
    page.locator("#settings-advanced-title").click()
    pacing = page.locator('.settings-group[data-group="Pacing"] .setting')
    expect(pacing.first).to_be_visible()
    assert _columns(pacing) >= 2
    page.goto(f"{dashboard_base_url}/#audiences")
    page.get_by_text("Platforms you turned off").click()
    cards = page.locator("#audiences-off-list .audience")
    expect(cards.first).to_be_visible()
    assert _columns(cards) == 2


def test_no_empty_box_without_suggestions(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/#suggestions")
    view = page.get_by_role("region", name="Suggestions view")
    expect(view.get_by_role("status")).to_contain_text("Nothing to suggest")
    expect(page.locator("#suggestions-card")).to_be_hidden()
    page.route(
        "**/api/suggestions",
        lambda route: route.fulfill(
            json={
                "reads": [],
                "suggestions": [
                    {
                        "id": 1,
                        "title": "Post later",
                        "detail": "",
                        "platform": "",
                        "rule": "x",
                        "action": "settings.set",
                        "input": {},
                        "evidence": {},
                    }
                ],
            }
        ),
    )
    page.reload()
    expect(page.locator("#suggestions-card")).to_contain_text("Post later")


@pytest.mark.parametrize("width", [390, 1280])
def test_no_page_sticks_out(page: Page, dashboard_base_url: str, width: int) -> None:
    page.set_viewport_size({"width": width, "height": 720})
    page.goto(dashboard_base_url)
    for view in VIEWS:
        page.goto(f"{dashboard_base_url}/#{view}")
        expect(page.locator(f"#view-{view}")).to_be_visible()
        page.wait_for_timeout(150)
        assert page.evaluate(STICKS_OUT) <= 1, view


def test_the_logo_is_in_small_letters(page: Page, dashboard_base_url: str) -> None:
    page.goto(dashboard_base_url)
    brand = page.locator(".rail-brand")
    expect(brand).to_have_text("ownwire")
    expect(brand).to_have_css("text-transform", "none")
