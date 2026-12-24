"""Use-case: a question on Today is answered and becomes an idea (M41S2)."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

pytestmark = pytest.mark.e2e

QUESTION = "E2E what do beginners worry about?"
#: Long enough to get no follow-up.
ANSWER = "E2E they fear the wrong thing" + ", and nobody tells them so" * 5


def _run(path: Path, statement: str, *params: str) -> None:
    conn = sqlite3.connect(path, timeout=10)
    try:
        conn.execute(statement, params)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def question(dashboard_base_url: str, dashboard_db_path: Path) -> Iterator[str]:
    """An open question: the test server runs no worker that would ask one."""
    key = str(uuid.uuid4())
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    _run(
        dashboard_db_path,
        "INSERT INTO questions (id, kind, subject_type, subject_id, text, language, "
        "asked_at) VALUES (?, 'opinion', 'question', ?, ?, 'en', ?)",
        *(key, key, QUESTION, now),
    )
    yield key
    _run(dashboard_db_path, "UPDATE questions SET parent_id = NULL")
    _run(dashboard_db_path, "UPDATE notes SET question_id = NULL")
    _run(dashboard_db_path, "DELETE FROM questions")


def _card(page: Page) -> Locator:
    return page.locator("#today-question")


def _undo(page: Page) -> None:
    page.get_by_role("region", name="Undo", exact=True).get_by_role(
        "button", name="Undo"
    ).click()


def test_an_answer_becomes_an_idea(
    page: Page, dashboard_base_url: str, question: str
) -> None:
    page.goto(dashboard_base_url)
    card = _card(page)
    expect(card.get_by_text(QUESTION)).to_be_visible()
    field = card.get_by_label("Your answer")
    card.get_by_role("button", name="Keep answer").click()
    expect(card.get_by_role("status")).to_have_text("Write a few words first.")

    field.fill(ANSWER)
    field.press("ControlOrMeta+Enter")
    expect(card.get_by_role("heading", name="Kept as a note")).to_be_focused()
    _undo(page)
    expect(field).to_have_value(ANSWER)
    card.get_by_role("button", name="Keep answer").click()

    card.get_by_role("button", name="Open note").click()
    notes = page.get_by_role("region", name="Notes view")
    note = notes.get_by_role("listitem").filter(has_text="the wrong thing")
    expect(note).to_be_focused()
    expect(note).to_contain_text(f"Answer to: {QUESTION}")
    note.get_by_role("button", name="Make an idea").click()
    box = page.get_by_role("dialog", name="New idea")
    expect(box.locator("#idea-from-note")).to_be_visible()
    box.get_by_role("button", name="Create Idea button").click()
    expect(box).to_be_hidden()

    notes.get_by_role("group", name="Show").get_by_role("button", name="Used").click()
    note.get_by_role("button", name="Open idea").click()
    expect(
        page.get_by_role("heading", name=f"Your answer to: {QUESTION}")
    ).to_be_visible()


def test_skip_and_later_can_be_undone(
    page: Page, dashboard_base_url: str, question: str
) -> None:
    page.goto(dashboard_base_url)
    card = _card(page)
    for act in ("Skip", "Later"):
        card.get_by_label("Your answer").fill("half")
        card.get_by_role("button", name=act).click()
        expect(card).to_be_hidden()
        page.reload()
        expect(page.locator("#today-needs")).not_to_contain_text("Loading")
        expect(card).to_be_hidden()
        page.request.post(f"{dashboard_base_url}/api/questions/{question}/reopen")
        page.reload()
        expect(card).to_be_visible()
    card.get_by_label("Your answer").fill("half a thought")
    card.get_by_role("button", name="Skip").click()
    _undo(page)
    expect(card.get_by_label("Your answer")).to_have_value("half a thought")


def test_what_is_being_typed_survives_a_refresh(
    page: Page, dashboard_base_url: str, question: str
) -> None:
    page.goto(dashboard_base_url)
    field = _card(page).get_by_label("Your answer")
    field.fill("still typing")
    with page.expect_response("**/api/questions/current"):
        page.goto(f"{dashboard_base_url}/#ideas")
        page.goto(f"{dashboard_base_url}/#today")
    expect(field).to_have_value("still typing")


def test_your_own_questions_are_one_per_line(
    page: Page, dashboard_base_url: str
) -> None:
    api = f"{dashboard_base_url}/api/settings"
    page.goto(f"{dashboard_base_url}/#settings/question_opinions")
    field = page.get_by_role("textbox", name="Your own questions")
    try:
        field.fill("One, with a comma?\nAnother?")
        page.locator("#settings-save").click()
        expect(page.locator("#settings-bar")).to_be_hidden()
        rows = page.request.get(api).json()["settings"]
        saved = next(row for row in rows if row["key"] == "question_opinions")
        assert saved["value"] == ["One, with a comma?", "Another?"]
        expect(field).to_have_value("One, with a comma?\nAnother?")
    finally:
        page.request.delete(f"{api}/question_opinions")


def test_a_short_answer_gets_one_more_question(
    page: Page, dashboard_base_url: str, question: str
) -> None:
    page.goto(dashboard_base_url)
    card = _card(page)
    field = card.get_by_label("Your answer")
    field.fill("E2E they fear tools")
    card.get_by_role("button", name="Keep answer").click()
    expect(card.get_by_role("heading", name="One more, if you like")).to_be_focused()
    expect(card.get_by_text("Can you give an example?")).to_be_visible()
    expect(card.get_by_text("E2E they fear tools")).to_be_visible()
    expect(card.get_by_role("button", name="Later")).to_have_count(0)

    field.fill("E2E one asked me last week")
    card.get_by_role("button", name="Keep answer").click()
    expect(card.get_by_role("heading", name="Kept as a note")).to_be_visible()
    _undo(page)
    expect(field).to_have_value("E2E one asked me last week")
    card.get_by_role("button", name="That is all").click()
    card.get_by_role("button", name="Open note").click()
    note = page.get_by_role("region", name="Notes view").locator("li:focus")
    expect(note).to_contain_text("E2E they fear tools")
    expect(note).not_to_contain_text("last week")


def test_review_shows_your_words_and_marks_what_you_did_not_say(
    page: Page, dashboard_base_url: str, dashboard_db_path: Path
) -> None:
    api = f"{dashboard_base_url}/api"
    said = "E2E müşteri çok bekledi, neden bilmiyorum"
    page.goto(dashboard_base_url)
    page.request.post(f"{api}/notes", data={"text": said})
    page.goto(f"{dashboard_base_url}/#notes")
    notes = page.get_by_role("region", name="Notes view")
    notes.get_by_role("listitem").filter(has_text=said).get_by_role(
        "button", name="Make an idea"
    ).click()
    box = page.get_by_role("dialog", name="New idea")
    box.get_by_label("Write the posts in").select_option("en")
    with page.expect_response("**/api/ideas") as made:
        box.get_by_role("button", name="Create Idea button").click()
    idea = made.value.json()["idea_id"]
    rows = page.request.get(f"{api}/ideas?q=bekledi").json()
    assert [row["post_language"] for row in rows if row["id"] == idea] == ["en"]
    # The model is off here; a row as it would write one.
    page.request.post(f"{api}/ideas/{idea}/platforms/mastodon/draft")
    _run(
        dashboard_db_path,
        "UPDATE contents SET body = ?, provider = 'freellmapi' WHERE idea_id = ?",
        "A client waited 9 weeks. Why?",
        idea,
    )

    def only_this(route) -> None:  # other tests leave ideas to review
        data = route.fetch().json()
        data["ideas"] = [row for row in data["ideas"] if row["idea_id"] == idea]
        route.fulfill(json=data)

    page.route("**/api/review/ideas", only_this)
    page.goto(f"{dashboard_base_url}/#review")
    view = page.get_by_role("region", name="Review view")
    expect(view.get_by_role("region", name="Your words").first).to_contain_text(said)
    expect(view.locator("mark.unsaid").first).to_have_text("9")
    expect(view.get_by_text("Not in your words: 9").first).to_be_visible()
    expect(view.get_by_text("Needs a look").first).to_be_visible()
