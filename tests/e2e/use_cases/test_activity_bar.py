"""Use-case: the activity bar says what the app is doing right now.

Any action (a non-GET request made through api.js) shows its label while it
runs, then how it ended. The right side shows background work from the left
panel's poll.
"""

from __future__ import annotations

import re
import time

import pytest
from playwright.sync_api import Page, Route, expect

pytestmark = pytest.mark.e2e


def test_an_action_shows_while_it_runs_then_how_it_ended(
    page: Page, dashboard_base_url: str
) -> None:
    def slow(route: Route) -> None:
        time.sleep(3)
        route.fulfill(status=201, json={"id": "x"})

    page.route("**/api/contents/*/mastodon/rerender", slow)
    page.goto(f"{dashboard_base_url}/")
    bar = page.get_by_role("status", name="Activity")
    now = bar.locator("#activity-now")
    expect(now).to_have_text("Ready")
    expect(bar.locator("#activity-background")).to_contain_text(
        re.compile(r"(OFF|REHEARSAL|LIVE) · scheduler")
    )

    # Every request goes through api.js, whose hook feeds the bar (no
    # patched window.fetch).
    page.evaluate(
        "() => { window.__done = import('/static/api.js').then((api) =>"
        " api.request('/api/contents/i1/mastodon/rerender', {method: 'POST'})); }"
    )
    expect(now).to_have_attribute("data-tone", "busy")
    expect(now).to_contain_text("Redrafting mastodon")
    page.evaluate("() => window.__done")
    expect(now).to_have_text(re.compile(r"^✓ Redrafting mastodon · done in"))
    expect(now).to_have_attribute("data-tone", "ok")
