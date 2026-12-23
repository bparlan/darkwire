"""Use-case: Chat, a drawer beside any page; absent while AI is off (M30, M39S2)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from use_cases.nav import tab

pytestmark = pytest.mark.e2e


def test_chat_is_hidden_while_ai_is_off(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")
    expect(tab(page, "Suggestions")).to_be_visible()
    expect(page.locator("#open-chat")).to_be_hidden()
    page.keyboard.press("c")
    expect(page.locator("#chat-drawer")).to_be_hidden()

    page.goto(f"{dashboard_base_url}/#chat")
    notice = page.get_by_role("dialog", name="Chat is off")
    expect(notice).to_be_visible()


def _model(page: Page, card: dict[str, Any], base: str) -> list[list[dict[str, str]]]:
    """Answer the chat routes in the browser; returns the threads that were sent."""
    sent: list[list[dict[str, str]]] = []
    waiting: list[dict[str, Any]] = []

    def ask(route: Route) -> None:
        sent.append(json.loads(route.request.post_data or "{}")["messages"])
        waiting.append(card)
        answer = {"answer": "Pause it.", "reads": [], "proposals": [card]}
        route.fulfill(json={**answer, "dropped": []})

    def confirm(route: Route) -> None:
        waiting.clear()
        page.request.post(f"{base}/api/ideas/{card['input']['idea_ids'][0]}/pause")
        route.fulfill(json={})

    page.route("**/api/chat/status", lambda r: r.fulfill(json={"enabled": True}))
    page.route("**/api/chat", ask)
    page.route(
        "**/api/chat/proposals", lambda r: r.fulfill(json={"proposals": waiting})
    )
    page.route("**/api/chat/proposals/7/confirm", confirm)
    return sent


def test_chat_stays_beside_the_page_and_a_confirmation_shows_there(
    page: Page, dashboard_base_url: str
) -> None:
    base, topic = dashboard_base_url, "Quokka chat"
    idea_id = page.request.post(
        f"{base}/api/ideas",
        data={"topic": topic, "content": "Some words.", "platforms": ["mastodon"]},
    ).json()["idea_id"]
    change = {"idea_ids": [idea_id], "paused": True}
    says = {
        "title": f"Pause: {topic}",
        "lines": [],
        "ideas": [{"name": topic, "words": "Some words."}],
    }
    card = {"id": 7, "action": "ideas.change", "input": change, "says": says}
    sent = _model(page, card, base)
    page.set_viewport_size({"width": 1500, "height": 900})
    page.goto(f"{base}/#ideas")
    row = page.locator(".idea-row").filter(has_text=topic)
    expect(row).to_be_visible()

    drawer = page.get_by_role("complementary", name="Chat")
    page.get_by_role("button", name="Chat, key c").click()
    field = drawer.get_by_label("Your question")
    expect(field).to_be_focused()
    field.fill("What about it?")
    field.press("Enter")
    expect(drawer.get_by_label("Conversation")).to_contain_text("Pause it.")
    assert sent == [[{"role": "user", "content": "What about it?"}]]
    proposal = drawer.get_by_label("Chat proposals").get_by_role("listitem").first
    expect(proposal.get_by_role("heading")).to_have_text(f"Pause: {topic}")
    expect(proposal.get_by_text("Some words.")).to_be_visible()
    raw = proposal.get_by_text(idea_id)  # there, but folded away
    expect(raw).to_be_hidden()
    proposal.get_by_text("Technical details").click()
    expect(raw).to_be_visible()
    drawer.get_by_role("button", name="Confirm").click()
    expect(drawer.get_by_role("status")).to_have_text(f"Done. Pause: {topic}.")
    expect(row.get_by_text("paused", exact=True)).to_be_visible()
    expect(drawer.get_by_text("Proposals waiting")).to_be_hidden()

    # The page made room, and the drawer stays when the page changes.
    main, side = page.locator("#main-content").bounding_box(), drawer.bounding_box()
    assert main and side and main["x"] + main["width"] <= side["x"] + 1
    page.get_by_role("button", name="Inbox", exact=True).click()
    expect(drawer).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()


def test_the_old_address_and_the_command_box_open_the_drawer(
    page: Page, dashboard_base_url: str
) -> None:
    sent = _model(page, {}, dashboard_base_url)
    page.goto(f"{dashboard_base_url}/#chat")
    drawer = page.get_by_role("complementary", name="Chat")
    expect(drawer).to_be_visible()
    expect(page.get_by_role("region", name="Today view")).to_be_visible()
    drawer.get_by_role("button", name="Close").click()
    expect(drawer).to_be_hidden()

    page.keyboard.press("ControlOrMeta+k")
    page.get_by_role("combobox", name="Page, campaign or command").fill("why so quiet")
    page.keyboard.press("Enter")
    expect(drawer.get_by_label("Your question")).to_have_value("why so quiet")
    assert sent == []  # put there, not sent
