"""Every page uses the same buttons, keys and fields (M50S7, docs/BRAND.md)."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e

PAGES = (
    "today review suggestions ideas notes articles site contents topics brands week "
    "scheduler history results inbox platforms audiences categories settings"
).split()
#: Heights in pixels: the menu and tabs, a button or field, a small button.
MENU, NORMAL, SMALL = 35, 28, 24
#: Things you press that are not buttons by look: cards, marks, the round "?".
OTHER = ".calendar-post, .platform-mark, .about"

FRAMED = """(other) => [...document.querySelectorAll('button')]
  .filter(n => n.offsetParent && !n.matches(other))
  .map(n => [n, getComputedStyle(n)])
  .filter(([n, c]) => c.borderTopWidth !== '0px')
  .map(([n, c]) => [Math.round(n.getBoundingClientRect().height),
                    c.fontSize, c.fontWeight, c.fontFamily, n.textContent.trim()])"""
KEYS = """() => [...document.querySelectorAll('kbd')].filter(n => n.offsetParent)
  .map(n => { const c = getComputedStyle(n);
              return [c.fontSize, c.fontWeight, c.fontFamily,
                      c.borderRadius].join() })"""
FIELDS = """() => [...document.querySelectorAll(
    'select, input:not([type=checkbox], [type=radio], [type=file])')]
  .filter(n => n.offsetParent)
  .map(n => [Math.round(n.getBoundingClientRect().height),
             getComputedStyle(n).fontSize, n.id])"""


def test_buttons_keys_and_fields_look_the_same_on_every_page(
    page: Page, dashboard_base_url: str
) -> None:
    page.set_viewport_size({"width": 1440, "height": 900})
    fonts: dict[int, set[tuple[str, ...]]] = {}
    keys: set[str] = set()
    for view in PAGES:
        page.goto(f"{dashboard_base_url}/?{view}#{view}")
        expect(page.locator(f"#view-{view}")).to_be_visible()
        page.wait_for_load_state("networkidle")
        for height, size, weight, family, text in page.evaluate(FRAMED, OTHER):
            assert height in (MENU, NORMAL, SMALL), (view, text, height)
            fonts.setdefault(height, set()).add((size, weight, family))
        keys.update(page.evaluate(KEYS))
        for height, size, name in page.evaluate(FIELDS):
            assert (height, size) == (NORMAL, "11.9px"), (view, name)
    assert {height: len(found) for height, found in fonts.items()} == dict.fromkeys(
        fonts, 1
    )
    assert fonts[MENU] == fonts[NORMAL]
    assert len(keys) == 1
