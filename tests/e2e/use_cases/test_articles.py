"""Use-case: an article is written, kept, exported (M43S1), approved (M43S2)."""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.use_cases.nav import open_view

pytestmark = pytest.mark.e2e

HOSTILE = """# Top

One *two **three** four* and `a <b>` [site](/x) [safe](https://safe.example/a_(b) "t")
<img src=x onerror="window.hit=1"> [bad](javascript:window.hit=1)
![A cat](https://tracker.example/cat.png) https://bare.example/x. snake_case_name

- first
- second
  1. inner

> quoted

```
<script>window.hit=1</script>
```

## Under
---
"""


def _view(page: Page) -> Locator:
    return page.get_by_role("region", name="Articles view")


def _start(page: Page, base: str, title: str) -> Locator:
    page.goto(base)
    open_view(page, "Articles")
    view = _view(page)
    view.get_by_label("Title of a new article").fill(title)
    view.get_by_role("button", name="New article").click()
    expect(view.get_by_role("heading", name=title, level=2)).to_be_visible()
    return view


def _undo(page: Page) -> Locator:
    return page.get_by_role("region", name="Undo", exact=True)


def _saved(view: Locator, version: int) -> None:
    expect(view.locator("#article-status")).to_contain_text(f"Version {version}, saved")


def test_write_save_and_go_back_to_an_old_version(
    page: Page, dashboard_base_url: str
) -> None:
    view = _start(page, dashboard_base_url, "E2E article one")
    text = view.get_by_label("Text (Markdown)")
    expect(text).to_be_focused()
    text.fill("First text")
    expect(view.get_by_role("region", name="Preview")).to_contain_text("First text")
    expect(view.locator("#article-status")).to_have_text("Unsaved changes.")

    # Unsaved text survives a walk through Darkwire.
    open_view(page, "Notes")
    open_view(page, "Articles")
    row = view.get_by_role("listitem").filter(has_text="E2E article one")
    expect(row).to_contain_text("Unsaved changes")
    row.get_by_role("link").click()
    expect(text).to_be_visible()
    expect(text).to_have_value("First text")
    text.press("ControlOrMeta+s")
    _saved(view, 2)

    text.fill("Second text")
    view.get_by_role("button", name="Save", exact=True).click()
    _saved(view, 3)
    view.get_by_text("Versions", exact=True).click()
    view.get_by_role("button", name="Open version 2 in the editor").click()
    expect(text).to_have_value("First text")
    view.get_by_role("button", name="Save", exact=True).click()
    _saved(view, 4)


def test_a_newer_version_is_never_written_over(
    page: Page, dashboard_base_url: str
) -> None:
    view = _start(page, dashboard_base_url, "E2E article two")
    article = page.url.rsplit("/", 1)[1]
    text = view.get_by_label("Text (Markdown)")
    text.fill("Mine")
    page.request.put(
        f"{dashboard_base_url}/api/articles/{article}",
        data={"version": 1, "body": "Theirs"},
    )
    view.get_by_role("button", name="Save", exact=True).click()
    expect(view.locator("#article-status")).to_contain_text("Your text is still here")
    expect(text).to_have_value("Mine")
    view.get_by_role("button", name="Discard changes").click()
    expect(text).to_have_value("Theirs")
    _undo(page).get_by_role("button", name="Undo").click()
    expect(text).to_have_value("Mine")
    view.get_by_role("button", name="Discard changes").click()
    expect(text).to_have_value("Theirs")


def test_the_preview_runs_and_loads_nothing(
    page: Page, dashboard_base_url: str
) -> None:
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))
    view = _start(page, dashboard_base_url, "E2E preview")
    view.get_by_label("Text (Markdown)").fill(HOSTILE)
    preview = view.locator("#article-preview")
    expect(preview.locator("h4")).to_have_text("Top")
    expect(preview.locator("h5")).to_have_text("Under")
    expect(preview.locator("em")).to_have_text("two three four")
    expect(preview.locator("em strong")).to_have_text("three")
    expect(preview.locator("p code")).to_have_text("a <b>")
    links = preview.locator("a").evaluate_all("all => all.map(a => a.href)")
    assert links == ["https://safe.example/a_(b)", "https://bare.example/x"]
    expect(preview).to_contain_text('<img src=x onerror="window.hit=1">')
    expect(preview).to_contain_text("Picture: A cat")
    expect(preview).to_contain_text("snake_case_name")
    expect(preview.locator("ul > li")).to_have_count(2)
    expect(preview.locator("ul ol > li")).to_have_text("inner")
    expect(preview.locator("blockquote")).to_have_text("quoted")
    expect(preview.locator("pre")).to_have_text("<script>window.hit=1</script>")
    assert preview.locator("img, script").count() == 0
    assert page.evaluate("window.hit") is None
    assert not [url for url in asked if "example" in url]
    view.get_by_role("button", name="Save", exact=True).click()
    _saved(view, 2)


def test_out_to_a_file_and_back(
    page: Page, dashboard_base_url: str, tmp_path: Path
) -> None:
    view = _start(page, dashboard_base_url, "E2E file")
    with page.expect_download() as download:
        view.get_by_role("button", name="Export").click()
    path = tmp_path / download.value.suggested_filename
    assert path.name == "e2e-file.md"
    download.value.save_as(path)
    path.write_text(path.read_text().replace("lang: en", "lang: en\ntime: x") + "New")
    view.get_by_label("Markdown file for this article").set_input_files(path)
    expect(view.locator("#article-status")).to_contain_text(
        "Not kept from its header: time"
    )
    expect(view.get_by_label("Text (Markdown)")).to_have_value("New")

    view.get_by_role("button", name="← Articles").click()
    other = tmp_path / "2026-01-02-imported.md"
    other.write_text("# E2E imported\n\nBody")
    view.get_by_label("Markdown file to import").set_input_files(other)
    expect(view.get_by_role("heading", name="E2E imported", level=2)).to_be_visible()
    view.get_by_text("For the site:").click()
    expect(view.get_by_label("Address name", exact=True)).to_have_value("imported")


def test_from_a_note_and_archived(page: Page, dashboard_base_url: str) -> None:
    page.goto(dashboard_base_url)
    page.request.post(
        f"{dashboard_base_url}/api/notes", data={"text": "E2E note words\n\nMore"}
    )
    open_view(page, "Notes")
    notes = page.get_by_role("region", name="Notes view")
    notes.get_by_role("button", name="Make an article: E2E note words").click()
    view = _view(page)
    expect(view.get_by_label("Text (Markdown)")).to_have_value("E2E note words\n\nMore")
    _undo(page).get_by_role("button", name="Undo").click()
    note = notes.get_by_role("listitem").filter(has_text="E2E note words")
    note.get_by_role("button", name="Make an article").click()
    expect(view.get_by_text("Made from a note")).to_be_visible()

    view.get_by_label("Agents may read").check()
    view.get_by_role("button", name="Archive", exact=True).click()
    expect(view.get_by_role("button", name="Archived · 2")).to_be_visible()
    view.get_by_role("button", name="Archived · 2").click()
    row = view.get_by_role("listitem").filter(has_text="Agents may read this")
    row.get_by_role("button", name="Delete for good").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete for good").click()
    expect(
        view.get_by_role("listitem").filter(has_text="E2E note words")
    ).to_have_count(1)


def test_checked_approved_rehearsed_and_changed(
    page: Page, dashboard_base_url: str
) -> None:
    view = _start(page, dashboard_base_url, "E2E approval")
    ready = view.get_by_role("region", name="Before it is published")
    approve = ready.get_by_role("button", name="Approve version")
    expect(ready).to_contain_text("Needed: The article has no text.")
    expect(approve).to_be_disabled()

    text = view.get_by_label("Text (Markdown)")
    text.fill("I walked. ![](/cat.webp)")
    view.get_by_text("For the site:").click()
    view.get_by_label("Description", exact=True).fill("A walk through one town. " * 3)
    view.get_by_label("Section").fill("essays")
    view.get_by_label("Categories, with commas").fill("english")
    expect(ready).to_contain_text("Save your changes first")
    text.press("ControlOrMeta+s")
    expect(ready).to_contain_text("Needed: Describe each picture")
    expect(approve).to_be_disabled()
    text.fill("I walked.")
    text.press("ControlOrMeta+s")
    expect(ready).to_contain_text("Ready, once you have looked at these.")

    ready.get_by_role("button", name="Approve version 3").click()
    expect(ready).to_contain_text("You approved this version")
    ready.get_by_role("button", name="Rehearse").click()
    expect(ready.get_by_label("The file")).to_contain_text('title: "E2E approval"')
    expect(ready).to_contain_text("Written on this computer only")

    text.fill("I walked on.")
    expect(ready.get_by_label("The file")).to_be_hidden()
    text.press("ControlOrMeta+s")
    expect(ready).to_contain_text("You approved version 3; this is version 4.")
    ready.get_by_role("button", name="Approve version 4").click()
    ready.get_by_role("button", name="Take approval back").click()
    expect(ready.get_by_role("button", name="Approve version 4")).to_be_enabled()

    ready.get_by_role("button", name="Approve version 4").click()
    expect(ready).to_contain_text("You approved this version")
    view.get_by_role("button", name="← Articles").click()
    row = view.get_by_role("listitem").filter(has_text="E2E approval")
    expect(row).to_contain_text("Approved")


def _ready_article(page: Page, base: str, title: str) -> None:
    fields = {
        "title": title,
        "description": "A walk through one town, and what it taught me about looking.",
        "section": "essays",
        "categories": ["english"],
        "body": "I walked.",
    }
    made = page.request.post(f"{base}/api/articles", data=fields).json()
    page.goto(f"{base}/#articles/{made['id']}")


def test_published_with_progress_and_taken_back(
    page: Page, publishing_base_url: str
) -> None:
    _ready_article(page, publishing_base_url, "E2E goes live")
    view = _view(page)
    ready = view.locator(".article-ready")
    expect(ready.get_by_role("button", name="Publish", exact=True)).to_be_hidden()
    ready.get_by_role("button", name="Approve version 1").click()
    ready.get_by_role("button", name="Publish", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("GitHub keeps the text for good")
    dialog.get_by_role("button", name="Publish").click()

    way = ready.get_by_role("list", name="The way to your website")
    expect(ready).to_contain_text("On its way to your website")
    expect(view.get_by_label("Text (Markdown)")).to_be_disabled()
    expect(way.locator('[aria-current="step"]')).to_contain_text("check", timeout=9_000)
    expect(ready.get_by_role("link", name="Open the page")).to_be_visible(
        timeout=15_000
    )
    expect(ready.get_by_role("heading")).to_have_text("On your website")
    expect(way.locator('[data-step="done"]')).to_have_count(4)
    expect(view.get_by_label("Text (Markdown)")).to_be_disabled()

    ready.get_by_role("button", name="Take back").click()
    page.get_by_role("dialog").get_by_role("button", name="Open the pull").click()
    expect(ready.get_by_role("link", name="Merge the removal")).to_be_visible()
    view.get_by_role("button", name="← Articles").click()
    row = view.get_by_role("listitem").filter(has_text="E2E goes live")
    expect(row).to_contain_text("Published")


def test_publishing_says_what_is_not_set_up(
    page: Page, dashboard_base_url: str
) -> None:
    _ready_article(page, dashboard_base_url, "E2E not set up")
    ready = _view(page).get_by_role("region", name="Before it is published")
    ready.get_by_role("button", name="Approve version 1").click()
    expect(ready).to_contain_text("SITE_GITHUB_TOKEN (.env)")
    expect(ready.get_by_role("button", name="Publish", exact=True)).to_be_disabled()
