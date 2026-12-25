"""Use-case: the website's posts in the Library (M42S1). No real site is read."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.use_cases.nav import open_view

pytestmark = pytest.mark.e2e

SITE = "https://example.com"
NEWER = "E2E newer <img src=x onerror=alert(1)>"
READ = {"site": SITE, "at": "2026-12-24T10:00:00+00:00", "posts": 4, "left_out": 2}
READ |= {"read_at": READ["at"], "error": None, "code": None}


def _run(path: Path, statement: str, *params: object) -> None:
    conn = sqlite3.connect(path, timeout=10)
    try:
        conn.execute(statement, params)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def site(page: Page, dashboard_base_url: str, dashboard_db_path: Path) -> Iterator[str]:
    """Four stored posts of a made-up site."""
    api = f"{dashboard_base_url}/api"
    page.request.put(f"{api}/settings", data={"values": {"site_url": SITE}})
    for name, title, lang, date, section, share in (
        ("older", "E2E older essay", "en", "2009", "essays", 1),
        ("newer", NEWER, "en", "2026-05-01", "notes", 1),
        ("yazi", "E2E Türkçe yazı", "tr", "2020-03", "essays", 1),
        ("guest", "E2E by a guest", "en", "2020", "library", 0),
    ):  # fmt: skip
        _run(
            dashboard_db_path,
            "INSERT INTO site_posts (name, url, title, description, lang, date, "
            "section, tags, shareable, seen_at) "
            "VALUES (?, ?, ?, 'About it', ?, ?, ?, ?, ?, '2026-12-24 10:00:00')",
            *(name, f"{SITE}/{name}/", title, lang, date, section),
            *(json.dumps([f"tag-{name}"]), share),
        )
    _run(
        dashboard_db_path,
        "INSERT OR REPLACE INTO runtime_flags (name, value) VALUES ('site_read', ?)",
        json.dumps(READ),
    )
    yield dashboard_base_url
    _run(dashboard_db_path, "DELETE FROM site_posts")
    _run(dashboard_db_path, "DELETE FROM runtime_flags WHERE name = 'site_read'")
    page.request.delete(f"{api}/settings/site_url")


def _view(page: Page) -> Locator:
    return page.get_by_role("region", name="Site posts view")


def _titles(page: Page) -> Locator:
    return _view(page).get_by_role("listitem").get_by_role("link")


def test_it_opens_on_english_posts_that_can_be_shared(page: Page, site: str) -> None:
    page.goto(site)
    open_view(page, "Site posts")
    view = _view(page)
    # Markup in a title is text; the newest comes first.
    expect(_titles(page)).to_have_text([NEWER, "E2E older essay"])
    expect(view.locator("img")).to_have_count(0)
    expect(view.get_by_text("2009 · essays · English")).to_be_visible()
    expect(view.get_by_text("2 left out")).to_be_visible()
    link = view.get_by_role("link", name="E2E older essay")
    expect(link).to_have_attribute("href", f"{SITE}/older/")

    view.get_by_label("Language").select_option("tr")
    expect(_titles(page)).to_have_text(["E2E Türkçe yazı"])
    view.get_by_label("Language").select_option("")
    view.get_by_label("Show").select_option("all")
    expect(view.get_by_text("4 of 4 posts")).to_be_visible()
    expect(view.get_by_text("Not for sharing")).to_have_count(1)
    view.get_by_label("Section").select_option("library")
    expect(_titles(page)).to_have_text(["E2E by a guest"])
    view.get_by_label("Section").select_option("")
    view.get_by_label("Search").fill("tag-OLDER")
    expect(_titles(page)).to_have_text(["E2E older essay"])


def test_a_shared_post_comes_last_and_opens_its_idea(page: Page, site: str) -> None:
    idea = {"topic": "E2E shared", "content": "C", "platforms": ["mastodon"]}
    page.request.post(f"{site}/api/ideas", data=idea | {"link_url": f"{SITE}/newer"})
    page.goto(f"{site}/#site")
    expect(_titles(page).last).to_have_text(re.compile("newer"))
    _view(page).get_by_role("button", name="Open the idea E2E shared").click()
    expect(page.get_by_role("region", name="Ideas view")).to_be_visible()


def test_a_refused_list_says_why_and_can_be_used_anyway(page: Page, site: str) -> None:
    asked: list[dict] = []
    failed = READ | {"error": "the new list lacks 3 of the 4 known posts"}
    state = {"last": failed | {"code": "fewer"}}

    def refresh(route) -> None:
        asked.append(route.request.post_data_json)
        if route.request.post_data_json["accept_fewer"]:
            state["last"] = READ
        route.fulfill(status=502, json={"detail": "x"})

    def posts(route) -> None:
        route.fulfill(json=route.fetch().json() | state)

    page.route("**/api/site/refresh", refresh)
    page.route("**/api/site/posts", posts)
    page.goto(f"{site}/#site")
    view = _view(page)
    view.get_by_role("button", name="Refresh").click()
    expect(view.get_by_text("lacks 3 of the 4 known posts")).to_be_visible()
    expect(_titles(page)).to_have_count(2)
    view.get_by_role("button", name="Use the new list").click()
    expect(view.get_by_text(re.compile(r"^Read .*2 left out"))).to_be_visible()
    expect(view.get_by_text("The last read failed")).to_have_count(0)
    assert [body["accept_fewer"] for body in asked] == [False, True]


def test_without_an_address_it_opens_the_setting(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/#site")
    view = _view(page)
    expect(view.get_by_role("button", name="Refresh")).to_be_hidden()
    view.get_by_role("button", name="Set the address").click()
    expect(page.get_by_role("textbox", name="Your website", exact=True)).to_be_visible()


def test_share_a_post_and_take_it_back(page: Page, site: str) -> None:
    passage = "A passage of the post that the operator picks and then makes shorter."
    sent: list[dict] = []

    def share(route) -> None:  # the made-up site has no texts to read
        if route.request.method == "GET":
            data = route.fetch().json()
            offer = {"passages": [passage], "questions": ["Is it so?"], "problem": None}
            route.fulfill(json=data | offer)
            return
        body = route.request.post_data_json
        sent.append(body)
        route.continue_(post_data=json.dumps(body | {"passage": ""}))

    page.route("**/api/site/posts/older/share", share)
    page.goto(f"{site}/#site")
    _view(page).get_by_role("button", name="Share: E2E older essay").click()
    box = page.get_by_role("dialog", name="Share a post")
    expect(box.get_by_label("The description")).to_be_checked()
    expect(box.get_by_role("button", name="Make the idea")).to_be_enabled()
    box.get_by_label("A passage of the post").select_option(label=passage)
    expect(box.get_by_label("The passage")).to_have_value(passage)
    box.get_by_label("The passage").fill("the operator picks")
    box.get_by_label("A question it answers").select_option(label="Is it so?")
    box.get_by_role("button", name="Make 3 ideas").click()
    expect(box).to_be_hidden()
    assert sent[0]["passage"] == "the operator picks"
    assert (sent[0]["description"], sent[0]["question"]) == (True, "Is it so?")
    assert "mastodon" in sent[0]["platforms"]

    again = _view(page).get_by_role("button", name="Share again: E2E older essay")
    expect(again).to_be_visible()
    again.click()
    expect(box.get_by_text("An idea has this text already.")).to_be_visible()
    expect(box.get_by_text("2 ideas share this post already")).to_be_visible()
    expect(box.get_by_role("button", name="Make the idea")).to_be_disabled()
    box.get_by_role("button", name="Close").click()

    page.get_by_role("region", name="Undo", exact=True).get_by_role(
        "button", name="Undo"
    ).click()
    expect(
        _view(page).get_by_role("button", name="Share: E2E older essay")
    ).to_be_visible()


def test_a_post_not_for_sharing_has_no_button(page: Page, site: str) -> None:
    page.goto(f"{site}/#site")
    _view(page).get_by_label("Show").select_option("all")
    expect(
        _view(page).get_by_text("4 of 4 posts").or_(_titles(page).last)
    ).to_be_visible()
    expect(_view(page).get_by_role("button", name=re.compile("guest"))).to_have_count(0)
