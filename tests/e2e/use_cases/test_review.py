"""Use-case: the Review page, one idea at a time (M36S1), with its keys.

Every draft of the idea stands side by side and starts as "will be approved".
A number drops one, Enter takes the step, z takes it back. A failed check is
left out of Enter; an edit is saved in place and can be undone.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e
REPO_ROOT = Path(__file__).resolve().parents[3]


def _idea(page: Page, base: str, topic: str, platforms: list[str]) -> str:
    idea_id = page.request.post(
        f"{base}/api/ideas",
        data={"topic": topic, "content": "A body.", "platforms": platforms},
    ).json()["idea_id"]
    for platform in platforms:
        page.request.post(f"{base}/api/ideas/{idea_id}/platforms/{platform}/draft")
    return idea_id


@pytest.fixture(autouse=True)
def platforms_on(page: Page, dashboard_base_url: str) -> Iterator[None]:
    """Review asks only about platforms that are on; the default is Mastodon."""

    def switch(on: bool) -> None:
        for name in ("bluesky", "linkedin"):
            url = f"{dashboard_base_url}/api/connections/{name}/switch"
            assert page.request.post(url, data={"on": on}).ok

    switch(True)
    yield
    switch(False)


def _open_review(page: Page, base: str, topic: str):
    """Open the Review page on one idea, from its row in the Ideas list."""
    page.goto(f"{base}/#ideas")
    page.get_by_role("button", name=f"Review the drafts for idea {topic}").click()
    return page.get_by_role("region", name="Review view")


def _states(page: Page, base: str, topic: str) -> dict[str, str]:
    rows = page.request.get(f"{base}/api/contents?q={topic}&latest_only=true").json()
    return {row["platform"]: row["state"] for row in rows}


def test_drop_one_approve_the_rest_and_undo(page: Page, dashboard_base_url: str):
    topic = "E2E review keys"
    # One long and one short platform: two cards with their own wording.
    _idea(page, dashboard_base_url, topic, ["linkedin", "mastodon"])
    view = _open_review(page, dashboard_base_url, topic)
    group = view.get_by_role("region", name=f"Drafts for {topic}")
    cards = group.locator(".review-card")
    expect(cards).to_have_count(2)
    expect(cards.first).to_be_focused()
    expect(group.get_by_role("button", name="Approve 2 posts (Enter)")).to_be_visible()

    page.keyboard.press("j")
    expect(cards.nth(1)).to_be_focused()
    page.keyboard.press("1")
    expect(cards.first).to_contain_text("Will be dropped")
    dropped = "mastodon" if "Mastodon" in cards.first.inner_text() else "linkedin"
    kept = "linkedin" if dropped == "mastodon" else "mastodon"
    expect(
        group.get_by_role("button", name="Approve 1 post, drop 1 (Enter)")
    ).to_be_visible()
    page.keyboard.press("Enter")

    note = view.get_by_role("status")
    expect(note).to_contain_text(f"{topic}: 1 approved, 1 dropped")
    expect(group).to_have_count(0)  # the next idea, or the end of the list
    states = _states(page, dashboard_base_url, topic)
    assert states[dropped] == "archived"
    assert states[kept] in ("approved", "eligible")

    page.keyboard.press("z")
    expect(note).to_contain_text(f"{topic}: 2 texts back in review")
    expect(cards).to_have_count(2)
    expect(cards.first).to_contain_text("Will be dropped")  # the choice is kept
    assert set(_states(page, dashboard_base_url, topic).values()) == {"draft"}


def test_a_text_that_stops_in_mid_sentence_is_named(
    page: Page, dashboard_base_url: str
):
    topic = "E2E review cut off"
    idea_id = page.request.post(
        f"{dashboard_base_url}/api/ideas",
        data={
            "topic": topic,
            "content": "Subscribe to new...",
            "platforms": ["mastodon"],
        },
    ).json()["idea_id"]
    page.request.post(
        f"{dashboard_base_url}/api/ideas/{idea_id}/platforms/mastodon/draft"
    )
    view = _open_review(page, dashboard_base_url, topic)
    group = view.get_by_role("region", name=f"Drafts for {topic}")
    expect(group.get_by_role("list", name="Problems")).to_contain_text(
        "The text looks cut off: it stops at “Subscribe to new...”"
    )
    expect(group.locator(".review-card")).to_contain_text("Needs a look")


def test_one_shared_text_for_several_platforms(page: Page, dashboard_base_url: str):
    """M36S2: one card, edited once, with a platform dropped or changed alone."""
    topic = "E2E review shared"
    _idea(page, dashboard_base_url, topic, ["bluesky", "mastodon"])
    view = _open_review(page, dashboard_base_url, topic)
    group = view.get_by_role("region", name=f"Drafts for {topic}")
    cards = group.locator(".review-card")
    expect(cards).to_have_count(1)
    expect(cards).to_contain_text("Short text")
    tabs = group.get_by_role("group", name=f"Platforms of this text for {topic}")
    expect(tabs.get_by_role("button")).to_have_count(2)

    page.keyboard.press("e")
    area = view.get_by_role("textbox", name=f"Text of the short text for {topic}")
    area.fill("One text for both.")
    page.keyboard.press("Control+Enter")
    expect(view.get_by_role("status")).to_contain_text("Text saved for 2 platforms")
    expect(cards).to_have_count(1)
    for platform in ("Bluesky", "Mastodon"):
        tabs.get_by_role("button", name=f"Show the {platform} post").click()
        expect(cards).to_contain_text(f"As posted on {platform}")
        expect(cards.locator(".draft-body").first).to_contain_text("One text for both")

    group.get_by_role("button", name=f"Drop the Mastodon post for {topic} only").click()
    expect(
        group.get_by_role("button", name="Approve 1 post, drop 1 (Enter)")
    ).to_be_visible()
    group.get_by_role("button", name=f"Keep the Mastodon post for {topic} only").click()

    group.get_by_role("button", name=f"Edit the Mastodon post for {topic} only").click()
    view.get_by_role("textbox", name=f"Text of the Mastodon post for {topic}").fill(
        "Mastodon alone."
    )
    page.keyboard.press("Control+Enter")
    expect(cards).to_have_count(2)  # it has its own card now
    page.keyboard.press("z")
    expect(cards).to_have_count(1)


def test_separate_drafts_become_shared_texts(page: Page, dashboard_base_url: str):
    """Drafts from before M36S2: one wording per platform, joined on request."""
    topic = "E2E review join"
    api = dashboard_base_url
    # Mastodon was the only short platform when its draft was written.
    idea_id = _idea(page, api, topic, ["mastodon"])
    page.request.post(f"{api}/api/ideas/{idea_id}/platforms/bluesky/draft")
    view = _open_review(page, api, topic)
    group = view.get_by_role("region", name=f"Drafts for {topic}")
    cards = group.locator(".review-card")
    expect(cards).to_have_count(2)

    group.get_by_role("button", name=f"Write shared texts for {topic}").click()
    expect(cards).to_have_count(1)
    expect(cards).to_contain_text("Short text")
    expect(
        group.get_by_role("button", name=f"Write shared texts for {topic}")
    ).to_have_count(0)

    page.keyboard.press("z")
    expect(cards).to_have_count(2)


def test_a_failed_check_waits_for_a_choice(page: Page, dashboard_base_url: str):
    topic = "E2E review failing"
    idea_id = _idea(page, dashboard_base_url, topic, ["bluesky", "mastodon"])
    page.request.put(
        f"{dashboard_base_url}/api/contents/{idea_id}/mastodon",
        data={"body": "Ask @nobody.we.know about it."},
    )
    view = _open_review(page, dashboard_base_url, topic)
    group = view.get_by_role("region", name=f"Drafts for {topic}")
    failing = group.locator('.review-card[data-choice="later"]')
    expect(failing).to_have_count(1)
    expect(failing).to_contain_text("A mention is not official")
    group.get_by_role("button", name="Approve 1 post, leave 1 (Enter)").click()
    expect(view.get_by_role("status")).to_contain_text("1 approved, 1 left for later")
    states = _states(page, dashboard_base_url, topic)
    assert states["mastodon"] == "draft"

    view = _open_review(page, dashboard_base_url, topic)
    group.get_by_role(
        "button", name=f"Approve the Mastodon draft for {topic} anyway"
    ).click()
    # Focus went back to the card, so Enter takes the step.
    expect(group.locator(".review-card")).to_be_focused()
    page.keyboard.press("Enter")
    expect(view.get_by_role("status")).to_contain_text("1 approved")
    assert _states(page, dashboard_base_url, topic)["mastodon"] != "draft"


def test_edit_in_place_and_take_it_back(page: Page, dashboard_base_url: str):
    topic = "E2E review edit"
    _idea(page, dashboard_base_url, topic, ["mastodon"])
    view = _open_review(page, dashboard_base_url, topic)
    card = view.locator(".review-card")
    expect(card).to_be_focused()

    page.keyboard.press("e")
    area = view.get_by_role("textbox", name=f"Text of the Mastodon draft for {topic}")
    expect(area).to_be_focused()
    area.fill("Better words.")
    page.keyboard.press("Control+Enter")
    expect(card.locator(".draft-body").first).to_have_text("Better words.")
    expect(card).to_contain_text("Will be approved")

    page.keyboard.press("z")
    expect(card.locator(".draft-body").first).to_have_text("A body.")


def test_two_changes_are_undone_one_after_the_other(
    page: Page, dashboard_base_url: str
):
    topic = "E2E review twice"
    _idea(page, dashboard_base_url, topic, ["mastodon", "bluesky"])
    view = _open_review(page, dashboard_base_url, topic)
    text = view.locator(".review-card .draft-body").first
    for words in ("First change.", "Second change."):
        expect(view.locator(".review-card")).to_be_focused()
        page.keyboard.press("e")
        view.get_by_role("textbox", name=f"Text of the short text for {topic}").fill(
            words
        )
        page.keyboard.press("Control+Enter")
        expect(text).to_contain_text(words)

    page.keyboard.press("z")
    expect(text).to_contain_text("First change")
    page.keyboard.press("z")
    expect(text).to_contain_text("A body")
    expect(view.get_by_role("status")).not_to_contain_text("stayed")
    expect(view.locator(".review-card")).to_have_count(1)


def _went_out(base: str, idea_id: str, platforms: list[str]) -> None:
    """Record a post of the idea's drafts four weeks ago in the server's database."""
    path = REPO_ROOT / "runtime" / "tmp" / f"e2e-{base.rsplit(':', 1)[1]}.db"
    at = (datetime.now(UTC) - timedelta(days=28)).isoformat()
    with closing(sqlite3.connect(path, timeout=10)) as conn, conn:
        for platform in platforms:
            conn.execute(
                "INSERT INTO post_history (idea_id, platform, status, content_id, "
                "last_posted_at) SELECT idea_id, platform, 'published', id, ? "
                "FROM contents WHERE idea_id = ? AND platform = ?",
                (at, idea_id, platform),
            )


def test_old_and_new_text_side_by_side_and_keeping_the_old(
    page: Page, dashboard_base_url: str
):
    """M36S3: what went out stands next to the new text; k keeps it."""
    topic = "E2E review return"
    idea_id = _idea(page, dashboard_base_url, topic, ["mastodon"])
    _went_out(dashboard_base_url, idea_id, ["mastodon"])
    page.request.put(
        f"{dashboard_base_url}/api/contents/{idea_id}/mastodon",
        data={"body": "A brand new wording."},
    )
    view = _open_review(page, dashboard_base_url, topic)
    card = view.locator(".review-card")
    old = card.get_by_role("region", name="Last posted text")
    expect(old).to_contain_text("A body")
    new = card.get_by_role("region", name="New text")
    expect(new).to_contain_text("A brand new wording.")
    expect(new.locator("mark").first).to_be_visible()
    expect(card).to_be_focused()

    page.keyboard.press("k")
    expect(card).to_contain_text("Will keep the old text")
    expect(card).to_contain_text("The old text goes out again, not before")
    page.keyboard.press("k")
    expect(card).to_contain_text("Will be approved")
    page.keyboard.press("k")
    page.keyboard.press("Enter")
    note = view.get_by_role("status")
    expect(note).to_contain_text(f"{topic}: 1 old text kept")

    page.keyboard.press("z")
    expect(note).to_contain_text(f"{topic}: 1 text back in review")
    expect(card).to_contain_text("Will keep the old text")  # the choice is kept
    expect(new).to_contain_text("A brand new wording.")


def test_both_rows_stay_and_a_platform_can_be_added(
    page: Page, dashboard_base_url: str
):
    """Short above, long below, for every idea; the platforms say where they stand."""
    topic = "E2E review rows"
    _idea(page, dashboard_base_url, topic, ["mastodon"])
    view = _open_review(page, dashboard_base_url, topic)
    short = view.get_by_role("region", name="Short form")
    long = view.get_by_role("region", name="Long form")
    expect(short).to_contain_text("To review here:Mastodon")
    expect(short).to_contain_text("nothing to compare")
    expect(short).to_contain_text("Not used by this idea:Bluesky")
    expect(long).to_contain_text("No long text to review.")

    long.get_by_role("button", name=f"Add LinkedIn to {topic}").click()
    expect(long.locator(".review-card")).to_contain_text("LinkedIn")
    expect(view.get_by_role("status")).to_contain_text("Text added for 1 platform")
    expect(view.locator(".review-card")).to_have_count(2)
    page.keyboard.press("z")
    expect(long).to_contain_text("Dropped:LinkedIn")


def test_a_new_version_takes_a_wish(page: Page, dashboard_base_url: str):
    topic = "E2E review wish"
    _idea(page, dashboard_base_url, topic, ["mastodon"])
    view = _open_review(page, dashboard_base_url, topic)
    asked: list[dict] = []

    def answer(route):
        asked.append(route.request.post_data_json)
        route.fulfill(json={"changed": [], "failed": []})

    page.route("**/api/texts/write", answer)
    wish = view.get_by_role("textbox", name="What to change in the")
    expect(view.locator(".review-card")).to_be_focused()
    page.keyboard.press("r")
    expect(wish).to_be_focused()
    page.keyboard.press("Escape")
    expect(wish).to_have_count(0)
    page.keyboard.press("r")
    wish.fill("shorter")
    page.keyboard.press("Enter")
    expect(view.get_by_role("status")).to_contain_text("No new text")
    page.keyboard.press("r")
    expect(wish).to_have_value("shorter")  # kept: nothing was written
    wish.fill("")
    page.keyboard.press("Enter")
    expect(view.get_by_role("status")).to_contain_text("No new text")
    assert [(a.get("wish"), a.get("fresh")) for a in asked] == [
        ("shorter", None),
        (None, True),
    ]
