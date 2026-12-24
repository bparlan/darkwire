"""Use-case: History says what happened in plain words (M40S2).

The E2E server has little history, so the lines are built here.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e


def _line(ts: str, kind: str, text: str, **more: Any) -> dict[str, Any]:
    base = {"platform": None, "ideas": [], "more": 0, "detail": "", "url": None}
    return {**base, "ts": ts, "kind": kind, "level": "info", "text": text, **more}


POSTED = _line(
    "2026-12-22T10:00:00+00:00",
    "publish.published",
    "Posted",
    platform="farcaster",
    ideas=["Grass"],
    url="https://farcaster.xyz/me/1",
)
REJECTED = _line(
    "2026-12-21T09:00:00+00:00",
    "content.rejected",
    "5 drafts rejected",
    ideas=["Grass", "Linktree", "Teaching"],
    more=2,
)
WOKE = _line("2026-12-21T08:00:00+00:00", "scheduler.woke", "The computer slept")


def _answer(route: Route) -> None:
    technical = "technical=true" in route.request.url
    lines = [POSTED, REJECTED, *([WOKE] if technical else [])]
    body = {"days": 7, "timezone": "UTC", "lines": lines, "cut": False}
    route.fulfill(json=body)


def test_days_with_lines_and_technical_events_on_request(
    page: Page, dashboard_base_url: str
) -> None:
    page.route("**/api/history?*", _answer)
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "History")
    view = page.get_by_role("region", name="History view")

    expect(view.get_by_role("status")).to_have_text("Last 7 days: 1 post went out.")
    expect(view.get_by_role("heading", level=3)).to_have_text(
        ["Tuesday 22 December", "Monday 21 December"]
    )
    lines = view.get_by_role("listitem")
    expect(lines).to_have_count(2)
    expect(lines.first).to_contain_text("Posted: Grass")
    expect(lines.first).to_contain_text("Farcaster")  # for screen readers
    expect(lines.first.locator("svg.platform-icon")).to_have_count(1)
    expect(lines.first.get_by_role("link", name="open post")).to_be_visible()
    expect(lines.last).to_contain_text(
        "5 drafts rejected: Grass, Linktree, Teaching and 2 more"
    )

    view.get_by_label("Technical events").check()
    expect(lines).to_have_count(3)


def test_the_real_answer_and_the_old_address(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/#timeline")
    view = page.get_by_role("region", name="History view")
    expect(view).to_be_visible()
    expect(page).to_have_url(f"{dashboard_base_url}/#history")
    view.get_by_label("Technical events").check()
    expect(view.get_by_role("listitem").first).to_be_visible()
    view.get_by_label("Period").select_option("90")
    expect(view.get_by_role("status")).to_contain_text("Last 90 days")
