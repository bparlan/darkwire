"""Use-case: the Calendar's week, where a post is moved to another time (M40S1).

The E2E server has no signed-in platform, so the forecast is always empty: the
page's answer is built here, and the times go to a server route of its own.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e

LABELS = ["09:00–11:00", "18:00–20:00"]


def _at(day: int, hour: int) -> datetime:
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    start = datetime.combine(tomorrow, datetime.min.time(), UTC)
    return start + timedelta(days=day - 1, hours=hour)


class Server:
    """A calendar that keeps the times it is given, as the real one does."""

    def __init__(self, page: Page) -> None:
        self.sent: list[dict[str, Any]] = []
        self.pinned: dict[str, str | None] = {"a": None, "b": None}
        self.stuck = False
        self.refuse = False
        self.slow = 0
        self.displaced: list[dict[str, Any]] = []
        page.route("**/api/calendar?*", lambda r: r.fulfill(json=self.week()))
        page.route("**/api/calendar/move", self.move)
        page.route("**/api/calendar/undo", self.undo)

    def move(self, route: Route) -> None:
        body = json.loads(route.request.post_data or "{}")
        content_id = body["content_id"]
        self.sent.append(body)
        before, self.pinned[content_id] = self.pinned[content_id], body["at"]
        if self.refuse:
            self.pinned[content_id] = before
            route.fulfill(status=409, json={"detail": "already posted"})
            return
        if self.slow:
            route.request.frame.page.wait_for_timeout(self.slow)
        undo = [{"content_id": content_id, "at": before}]
        route.fulfill(json={**self.week(), "undo": undo, "displaced": self.displaced})

    def undo(self, route: Route) -> None:
        body = json.loads(route.request.post_data or "{}")
        self.sent.append(body)
        for entry in body["times"]:
            self.pinned[entry["content_id"]] = entry["at"]
        route.fulfill(json=self.week())

    def entry(self, content_id: str, topic: str, platform: str) -> dict[str, Any]:
        return {
            "content_id": content_id,
            "idea_id": f"idea-{content_id}",
            "idea_topic": topic,
            "platform": platform,
            "body": f"Words of {topic}.",
            "pinned_at": self.pinned[content_id],
        }

    def post(self, entry: dict[str, Any], at: str) -> dict[str, Any]:
        when = datetime.fromisoformat(at)
        row = {9: 0, 10: 0, 18: 1, 19: 1}.get(when.hour)
        place = {"row": row, "day": when.date().isoformat()}
        return {**entry, "at": at, "done": False, "url": None, **place}

    def week(self) -> dict[str, Any]:
        quokka = self.entry("a", "Quokka", "mastodon")
        wombat = {**self.entry("b", "Wombat", "x"), "pin": None, "why": "repeat"}
        posts, waiting, stuck = [], [], []
        if self.stuck:
            stuck = [{**quokka, "why": "content paused", "pinned_at": _iso(1, 9)}]
        else:
            posts.append(self.post(quokka, self.pinned["a"] or _iso(1, 9)))
        if self.pinned["b"]:
            posts.append(self.post(wombat, self.pinned["b"]))
        else:
            waiting.append(wombat)
        days = [_at(n, 0).date().isoformat() for n in range(7)]
        return {
            "now": datetime.now(UTC).isoformat(),
            "timezone": "UTC",
            "mode": "dry",
            "publish_enabled": True,
            "week": 0,
            "weeks": 2,
            "days": days,
            "always": False,
            "rows": [
                {
                    "label": label,
                    "cells": [
                        {
                            "day": day,
                            "opens": _iso(n, hour),
                            "closes": _iso(n, hour + 2),
                        }
                        for n, day in enumerate(days)
                    ],
                }
                for label, hour in zip(LABELS, (9, 18), strict=True)
            ],
            "posts": posts,
            "waiting": waiting,
            "stuck": stuck,
            "stale": False,
            "caps": {"x": 1, "mastodon": 4},
            "gaps": {"platform_minutes": 90, "global_minutes": 15},
            "last_day": _iso(14, 0),
        }


def _iso(day: int, hour: int) -> str:
    return _at(day, hour).isoformat()


def _cell(page: Page, row: int, day: int) -> Locator:
    grid = page.get_by_role("table", name="Posts by day and posting time")
    return grid.locator("tbody tr").nth(row).locator("td").nth(day)


def test_calendar_opens_on_the_week_and_a_post_is_dragged(
    page: Page, dashboard_base_url: str
) -> None:
    server = Server(page)
    page.goto(f"{dashboard_base_url}/")
    page.get_by_role("button", name="Calendar", exact=True).click()
    view = page.get_by_role("region", name="Week view")
    expect(view).to_be_visible()
    expect(view.get_by_role("status")).to_contain_text("nothing is posted")
    card = view.get_by_role("button", name="Quokka on Mastodon")
    expect(_cell(page, 0, 1).get_by_role("button", name="Quokka")).to_be_visible()

    card.drag_to(_cell(page, 1, 3))
    moved = _cell(page, 1, 3).get_by_role("button", name="Quokka on Mastodon")
    expect(moved).to_contain_text("fixed")
    assert datetime.fromisoformat(server.sent[0]["at"]) == _at(3, 18)

    # Two posts with a set time keep the gap: the second one goes after it.
    waiting = view.get_by_role("region", name="Approved, not in these days")
    waiting.get_by_role("button", name="Set a time for Wombat on X").drag_to(
        _cell(page, 1, 3)
    )
    second = _cell(page, 1, 3).get_by_role("button", name="Wombat on X")
    expect(second).to_be_visible()
    assert datetime.fromisoformat(server.sent[1]["at"]) == _at(3, 18) + timedelta(
        minutes=15
    )
    expect(waiting).to_be_hidden()

    page.keyboard.press("z")
    expect(waiting).to_be_visible()
    assert server.sent[2]["times"] == [{"content_id": "b", "at": None}]


def test_a_move_shows_at_once_and_a_refused_one_goes_back(
    page: Page, dashboard_base_url: str
) -> None:
    server = Server(page)
    page.goto(f"{dashboard_base_url}/#week")
    view = page.get_by_role("region", name="Week view")
    expect(_cell(page, 0, 1).get_by_role("button", name="Quokka")).to_be_visible()
    held: list[Route] = []
    page.route(
        "**/api/calendar/move", lambda route: held.append(route)
    )  # the server takes its time
    view.get_by_role("button", name="Quokka on Mastodon").drag_to(_cell(page, 1, 3))
    expect(_cell(page, 1, 3).get_by_role("button", name="Quokka")).to_be_visible()
    assert len(held) == 1

    server.refuse = True
    server.move(held[0])
    notice = page.get_by_role("dialog", name="The time was not changed")
    expect(notice).to_contain_text("already posted")
    expect(_cell(page, 0, 1).get_by_role("button", name="Quokka")).to_be_visible()


def test_a_day_with_no_room_says_so_and_a_displaced_post_is_named(
    page: Page, dashboard_base_url: str
) -> None:
    server = Server(page)
    server.pinned["b"] = _iso(3, 9)
    page.goto(f"{dashboard_base_url}/#week")
    view = page.get_by_role("region", name="Week view")
    wombat = view.get_by_role("button", name="Wombat on X")
    expect(wombat).to_be_visible()
    server.displaced = [
        {
            "content_id": "a",
            "idea_topic": "Quokka",
            "platform": "x",
            "at": _iso(5, 9),
        }
    ]
    wombat.drag_to(_cell(page, 1, 4))
    expect(page.locator("#help-line")).to_contain_text("takes 1 post a day")


def test_a_time_is_written_or_given_back_without_a_mouse(
    page: Page, dashboard_base_url: str
) -> None:
    server = Server(page)
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Week")
    page.get_by_role("button", name="Quokka on Mastodon").press("Enter")
    dialog = page.get_by_role("dialog", name="Quokka on Mastodon")
    expect(dialog).to_contain_text("Words of Quokka.")
    expect(dialog.get_by_role("button", name="Let ownwire choose")).to_be_hidden()
    wanted = _at(2, 12).strftime("%Y-%m-%dT%H:%M")
    dialog.get_by_label("Goes out").fill(wanted)
    dialog.get_by_role("button", name="Set time").click()
    expect(dialog).to_be_hidden()
    assert datetime.fromisoformat(server.sent[0]["at"]) == _at(2, 12)

    # Noon is in no posting window: it has a row of its own.
    expect(page.get_by_role("row", name="Other times")).to_contain_text("Quokka")
    page.get_by_role("button", name="Quokka on Mastodon").click()
    dialog.get_by_role("button", name="Let ownwire choose").click()
    expect(page.get_by_role("row", name="Other times")).to_have_count(0)
    assert server.sent[1]["content_id"] == "a" and server.sent[1]["at"] is None


def test_an_empty_window_offers_what_waits_and_a_stopped_post_says_why(
    page: Page, dashboard_base_url: str
) -> None:
    server = Server(page)
    server.stuck = True
    page.goto(f"{dashboard_base_url}/#week")
    stuck = page.get_by_role("region", name="Cannot go out at the set time")
    expect(stuck).to_contain_text("Quokka on Mastodon")
    expect(stuck).to_contain_text("content paused")

    _cell(page, 0, 4).get_by_role("button", name="Choose a post for").press("Enter")
    picker = page.locator("#slot-dialog")
    picker.get_by_role("button", name="Wombat on X").click()
    expect(_cell(page, 0, 4).get_by_role("button", name="Wombat on X")).to_be_visible()
    assert datetime.fromisoformat(server.sent[0]["at"]) == _at(4, 9)


def test_a_second_press_while_loading_stays_in_range(
    page: Page, dashboard_base_url: str
) -> None:
    Server(page)
    page.goto(f"{dashboard_base_url}/#week")
    view = page.get_by_role("region", name="Week view")
    later = view.get_by_role("button", name="The days after")
    expect(view.locator("button.calendar-post").first).to_be_visible()
    page.route("**/api/calendar?week=1*", lambda route: None)  # never answers

    later.click()
    expect(later).to_be_disabled()
    expect(view.get_by_role("button", name="The days before")).to_be_enabled()


def test_the_real_calendar_answers_with_nothing_signed_in(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/#week")
    view = page.get_by_role("region", name="Week view")
    expect(view.get_by_role("columnheader")).to_have_count(8)
    expect(view.get_by_role("status")).not_to_contain_text("Could not")
    view.get_by_role("button", name="The days after").click()
    expect(view.get_by_role("button", name="The days after")).to_be_disabled()
