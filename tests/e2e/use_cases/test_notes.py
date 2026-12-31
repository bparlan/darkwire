"""Use-case: a thought is kept, and becomes an idea later (M41S1)."""

from __future__ import annotations

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.use_cases.nav import open_view

pytestmark = pytest.mark.e2e


def _view(page: Page) -> Locator:
    return page.get_by_role("region", name="Notes view")


def _note(page: Page, words: str) -> Locator:
    return _view(page).get_by_role("listitem").filter(has_text=words)


def _undo(page: Page) -> Locator:
    return page.get_by_role("region", name="Undo", exact=True)


def _show(page: Page, name: str) -> None:
    _view(page).get_by_role("group", name="Show").get_by_role(
        "button", name=name
    ).click()


def _keep(page: Page, base: str, text: str) -> dict:
    return page.request.post(f"{base}/api/notes", data={"text": text}).json()


def test_write_edit_drop_and_delete(page: Page, dashboard_base_url: str) -> None:
    page.goto(dashboard_base_url)
    open_view(page, "Notes")
    text = _view(page).get_by_label("New note")
    text.fill("E2E half a thought\nsecond line")
    text.press("ControlOrMeta+Enter")
    note = _note(page, "E2E half a thought")
    expect(note).to_be_visible()
    expect(text).to_have_value("")

    note.get_by_role("button", name="Edit").click()
    field = _view(page).get_by_label("Note text")
    expect(field).to_be_focused()
    field.fill("E2E a whole thought")
    _show(page, "Open")  # reading the page again keeps what is being typed
    expect(field).to_have_value("E2E a whole thought")
    _view(page).get_by_role("button", name="Save").click()
    note = _note(page, "E2E a whole thought")
    expect(note).to_contain_text("edited")

    note.get_by_role("button", name="Drop").click()
    expect(note).to_have_count(0)
    _undo(page).get_by_role("button", name="Undo").click()
    expect(note).to_be_visible()

    note.get_by_role("button", name="Drop").click()
    expect(note).to_have_count(0)
    _show(page, "Dropped")
    note.get_by_role("button", name="Delete for good").click()
    ask = page.get_by_role("dialog", name="Delete this note for good?")
    ask.get_by_role("button", name="Delete for good").click()
    expect(note).to_have_count(0)


def test_keep_from_new_idea_then_make_the_idea(
    page: Page, dashboard_base_url: str
) -> None:
    base = dashboard_base_url
    page.goto(f"{base}/#history")
    page.keyboard.press("n")
    box = page.get_by_role("dialog", name="New idea")
    typed = "E2E a client asked about vesting. #Vesting"
    box.get_by_label("Content", exact=True).fill(typed)
    box.get_by_role("button", name="Keep as note").click()
    expect(box).to_be_hidden()
    expect(_undo(page)).to_contain_text("Kept as a note")
    assert page.request.get(f"{base}/api/ideas", params={"q": "vesting"}).json() == []

    open_view(page, "Notes")
    note = _note(page, "about vesting")
    expect(note).to_contain_text(typed)
    note.get_by_role("button", name="Make an idea").click()
    expect(box.locator("#idea-from-note")).to_be_visible()
    expect(box.get_by_role("button", name="Keep as note")).to_be_hidden()
    # Closing and coming back keeps the text and where it came from.
    box.get_by_role("button", name="Close").click()
    page.get_by_role("button", name="New idea").first.click()
    expect(box.locator("#idea-from-note")).to_be_visible()
    box.get_by_role("button", name="Create Idea button").click()
    expect(box).to_be_hidden()
    expect(note).to_have_count(0)

    _undo(page).get_by_role("button", name="Undo").click()
    expect(note).to_be_visible()  # its idea is gone, so it is open again

    note.get_by_role("button", name="Make an idea").click()
    box.get_by_role("button", name="Create Idea button").click()
    expect(note).to_have_count(0)
    _show(page, "Used")
    note.get_by_role("button", name="Open idea").click()
    idea = page.get_by_role("region", name="Ideas view")
    expect(idea.get_by_role("heading", name="From your note")).to_be_visible()
    expect(idea.get_by_text(typed)).to_be_visible()  # the tag is still in it


def test_a_half_written_idea_is_not_replaced(
    page: Page, dashboard_base_url: str
) -> None:
    note = _keep(page, dashboard_base_url, "E2E the note text")
    page.goto(f"{dashboard_base_url}/#notes/{note['id']}")
    expect(_note(page, "E2E the note text")).to_be_focused()
    page.keyboard.press("n")
    box = page.get_by_role("dialog", name="New idea")
    text = box.get_by_label("Content", exact=True)
    text.fill("Half written")
    box.get_by_role("button", name="Close").click()

    make = _note(page, "E2E the note text").get_by_role("button", name="Make an idea")
    make.click()
    ask = page.get_by_role("dialog", name="Replace what you wrote?")
    ask.get_by_role("button", name="Keep my text").click()
    expect(text).to_have_value("Half written")
    expect(box.locator("#idea-from-note")).to_be_hidden()
    box.get_by_role("button", name="Close").click()

    make.click()
    ask.get_by_role("button", name="Use the note").click()
    expect(text).to_have_value("E2E the note text")
    box.get_by_role("button", name="Unlink").click()
    expect(box.get_by_role("button", name="Keep as note")).to_be_visible()


def test_the_command_box_opens_a_new_note(page: Page, dashboard_base_url: str) -> None:
    page.goto(dashboard_base_url)
    page.keyboard.press("ControlOrMeta+k")
    page.keyboard.type("new note")
    page.keyboard.press("Enter")
    expect(_view(page).get_by_label("New note")).to_be_focused()


def test_find_notes_by_word_and_tag(page: Page, dashboard_base_url: str) -> None:
    base = dashboard_base_url
    _keep(page, base, "E2E Dune has no story left, says İstanbul")
    _keep(page, base, "E2E vesting explained")
    page.goto(base)
    open_view(page, "Notes")
    dune, vesting = _note(page, "E2E Dune"), _note(page, "E2E vesting")

    dune.get_by_role("button", name="Add tags").click()
    field = _view(page).get_by_label("Tags, separated by commas")
    expect(field).to_be_focused()
    field.fill("#Film, essays")
    field.press("Enter")
    expect(dune.get_by_role("button", name="Notes tagged Film")).to_be_visible()

    search = _view(page).get_by_label("Search notes")
    search.fill("istanbul")
    expect(vesting).to_have_count(0)
    expect(dune).to_be_visible()
    search.fill("nothing like this")
    expect(_view(page).get_by_role("status")).to_contain_text("Nothing found")
    search.fill("")
    expect(vesting).to_be_visible()

    tags = _view(page).get_by_role("group", name="Tags", exact=True)
    tags.get_by_role("button", name="Notes tagged Film").click()
    expect(vesting).to_have_count(0)
    # Taking away a tag's last note shows every note again.
    dune.get_by_role("button", name="Change tags").click()
    field.fill("")
    _view(page).get_by_role("button", name="Save tags").click()
    expect(vesting).to_be_visible()
    expect(tags).to_contain_text("No tags yet")


def test_a_new_note_takes_its_tags_with_it(page: Page, dashboard_base_url: str) -> None:
    page.goto(dashboard_base_url)
    open_view(page, "Notes")
    view = _view(page)
    view.get_by_label("New note").fill("E2E tagged from the start")
    view.get_by_label("Tags to begin with").fill("travel, #ideas")
    view.get_by_role("button", name="Keep note").click()
    note = _note(page, "E2E tagged from the start")
    expect(note.get_by_role("button", name="Notes tagged travel")).to_be_visible()
    expect(note.get_by_role("button", name="Notes tagged ideas")).to_be_visible()
    expect(view.get_by_label("Tags to begin with")).to_have_value("")


def test_tags_in_use_are_offered_while_typing(
    page: Page, dashboard_base_url: str
) -> None:
    api = f"{dashboard_base_url}/api/notes"
    for text, tags in (("E2E offer one", ["cinema", "offer"]), ("E2E two", ["cinema"])):
        page.request.post(api, data={"text": text, "tags": tags})
    page.goto(dashboard_base_url)
    open_view(page, "Notes")
    view = _view(page)
    expect(_note(page, "E2E offer one")).to_be_visible()
    field = view.get_by_label("Tags to begin with")
    offer = view.locator(".note-write").get_by_role("group", name="Tags in use")
    expect(offer).to_be_hidden()

    field.focus()
    expect(offer.get_by_role("button").first).to_have_text("+ cinema")  # most used
    field.press_sequentially("off")
    expect(offer.get_by_role("button")).to_have_text(["+ offer"])
    offer.get_by_role("button", name="Add the tag offer").click()
    expect(field).to_have_value("offer, ")
    expect(field).to_be_focused()
    # The next one, after the comma.
    offer.get_by_role("button", name="Add the tag cinema").click()
    expect(field).to_have_value("offer, cinema, ")

    # Leaving the field moves nothing, so the click on the button counts.
    keep = view.get_by_role("button", name="Keep note")
    before = keep.bounding_box()
    view.get_by_label("New note").fill("E2E with picked tags")
    assert keep.bounding_box() == before
    keep.click()
    expect(offer).to_be_hidden()
    note = _note(page, "E2E with picked tags")
    expect(note.get_by_role("button", name="Notes tagged offer")).to_be_visible()
    expect(note.get_by_role("button", name="Notes tagged cinema")).to_be_visible()

    note.get_by_role("button", name="Change tags").click()
    own = view.get_by_label("Tags, separated by commas")
    own.fill("cin")
    view.get_by_role("button", name="Add the tag cinema").click()
    own.press("Enter")
    expect(note.get_by_role("button", name="Notes tagged offer")).to_have_count(0)
    expect(note.get_by_role("button", name="Notes tagged cinema")).to_be_visible()
