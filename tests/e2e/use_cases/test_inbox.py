"""Use-case: the Inbox empties itself, and hides who the operator tires of (M40S2).

The E2E server reads no platform, so a small server here keeps the items.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e

KINDS = {"all": {"reply", "mention", "quote"}, "replies": {"reply", "quote"}}
KINDS["mentions"] = {"mention"}


def _item(number: int, author: str, kind: str, days: int) -> dict[str, Any]:
    at = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    return {
        "id": number,
        "platform": "x",
        "author": author,
        "author_name": "",
        "kind": kind,
        "text": f"{kind} number {number}",
        "url": f"https://x.com/i/{number}",
        "post_url": None,
        "published_at": at,
        "fetched_at": at,
        "read_at": None,
        "can_hide": True,
    }


class Server:
    """Items, who is hidden, and the answers the page needs."""

    def __init__(self, page: Page) -> None:
        self.items = [
            _item(1, "@ann", "reply", 1),
            _item(2, "@noise", "mention", 2),
            _item(3, "@noise", "reply", 3),
            _item(4, "@old", "reply", 30),
        ]
        self.hidden: list[str] = []
        page.route("**/api/inbox?*", self.list)
        page.route("**/api/inbox/read", self.read)
        page.route("**/api/inbox/senders", self.senders)

    def shown(self, show: str = "all") -> list[dict[str, Any]]:
        return [
            {**i, "is_new": i["read_at"] is None and i["author"] != "@old"}
            for i in self.items
            if i["kind"] in KINDS[show] and i["author"] not in self.hidden
        ]

    def new(self, show: str = "all") -> int:
        return sum(item["is_new"] for item in self.shown(show))

    def list(self, route: Route) -> None:
        asked = parse_qs(urlparse(route.request.url).query)
        items = self.shown(asked["show"][0])
        if "unread" in asked:
            items = [item for item in items if item["is_new"]]
        hidden = [{"platform": "x", "author": a, "items": 2} for a in self.hidden]
        body = {
            "items": items,
            "unread": self.new(),
            "counts": {show: self.new(show) for show in KINDS},
            "new_days": 14,
            "hidden": hidden,
            "sources": [{"platform": "x", "at": None, "errors": []}],
        }
        route.fulfill(json=body)

    def read(self, route: Route) -> None:
        body = json.loads(route.request.post_data or "{}")
        wanted = body.get("ids") or [i["id"] for i in self.shown(body["show"])]
        changed = []
        for item in self.items:
            if item["id"] in wanted and bool(item["read_at"]) == bool(
                body.get("unread")
            ):
                item["read_at"] = None if body.get("unread") else "2026-12-24T00:00:00Z"
                changed.append(item["id"])
        answer = {"changed": len(changed), "ids": changed, "unread": self.new()}
        route.fulfill(json=answer)

    def senders(self, route: Route) -> None:
        body = json.loads(route.request.post_data or "{}")
        self.hidden = [body["author"]] if body["hidden"] else []
        route.fulfill(json={"changed": True, "unread": self.new()})


@pytest.fixture
def inbox(page: Page, dashboard_base_url: str) -> tuple[Server, Locator]:
    server = Server(page)
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Inbox")
    return server, page.get_by_role("region", name="Inbox view")


def _rows(view: Locator) -> Locator:
    return view.get_by_role("list", name="Inbox items").locator(":scope > li")


def test_opening_an_item_marks_it_read_and_it_can_be_new_again(
    page: Page, inbox: tuple[Server, Locator]
) -> None:
    server, view = inbox
    rows, status = _rows(view), view.get_by_role("status")
    expect(status).to_contain_text("3 new")
    expect(rows).to_have_count(4)
    expect(view.locator(".reply-item--new")).to_have_count(3)  # not the old one

    rows.first.locator("summary").click()
    expect(rows.first.get_by_role("link", name="Answer on X")).to_be_visible()
    expect(status).to_contain_text("2 new")
    expect(rows).to_have_count(4)  # it stays where it was
    assert server.items[0]["read_at"]

    rows.first.get_by_role("button", name="Mark as new").click()
    expect(status).to_contain_text("3 new")

    rows.last.locator("summary").press("Enter")
    expect(rows.last.get_by_role("link", name="Answer on X")).to_be_visible()
    expect(rows.last.get_by_role("button", name="Mark as new")).to_have_count(0)


def test_filters_and_mark_all_read_with_undo(
    page: Page, inbox: tuple[Server, Locator]
) -> None:
    _, view = inbox
    rows, status = _rows(view), view.get_by_role("status")
    view.get_by_role("button", name="Mentions · 1 new").click()
    expect(rows).to_have_count(1)
    view.get_by_role("button", name="Replies to my posts · 2 new").click()
    expect(rows).to_have_count(3)
    view.get_by_label("Only new").check()
    expect(rows).to_have_count(2)

    view.get_by_role("button", name="Mark all read").click()
    expect(status).to_have_text("Nothing new.")
    expect(view.get_by_role("button", name="Everything · 1 new")).to_be_visible()
    page.get_by_role("region", name="Undo", exact=True).get_by_role(
        "button", name="Undo"
    ).click()
    expect(rows).to_have_count(2)


def test_not_interested_hides_a_sender_until_shown_again(
    page: Page, inbox: tuple[Server, Locator]
) -> None:
    _, view = inbox
    rows = _rows(view)
    rows.nth(1).locator("summary").click()
    rows.nth(1).get_by_role("button", name="Not interested").click()
    expect(rows).to_have_count(2)
    expect(page.locator("#undo-text")).to_have_text("@noise hidden on X")

    view.get_by_text("Hidden senders (1)").click()
    view.get_by_role("button", name="Show @noise again").click()
    expect(rows).to_have_count(4)
    expect(view.get_by_text("Hidden senders")).to_be_hidden()


def test_an_address_opens_one_item(
    page: Page, inbox: tuple[Server, Locator], dashboard_base_url: str
) -> None:
    server, view = inbox
    page.goto(f"{dashboard_base_url}/#inbox/3")
    opened = view.locator("details[open]").filter(has_text="Answer on X")
    expect(opened).to_contain_text("reply number 3")
    expect(view.get_by_role("status")).to_contain_text("2 new")
    assert server.items[2]["read_at"]
