"""Use-case: try everything in the preview, with nothing real behind it."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.use_cases.conftest import REPO_ROOT, _free_port, _wait_for_health
from tests.e2e.use_cases.nav import open_view

pytestmark = pytest.mark.e2e

PLATFORMS = {
    *("mastodon", "bluesky", "threads", "x", "linkedin"),
    *("facebook_pages", "farcaster"),
}


@pytest.fixture(scope="module")
def preview(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, Path]]:
    home, port = tmp_path_factory.mktemp("preview"), _free_port()
    with (home / "out.txt").open("w") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "scripts.preview", "fresh"],
            cwd=REPO_ROOT,
            env={
                **os.environ,
                "DARKWIRE_PREVIEW_HOME": str(home),
                "DARKWIRE_PREVIEW_PORT": str(port),
            },
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            yield _wait_for_health(port), home
        finally:
            proc.terminate()
            proc.wait(timeout=20)


def test_every_platform_posts_into_the_pretend_world(
    page: Page, preview: tuple[str, Path]
) -> None:
    base, home = preview
    page.goto(base)
    expect(page.get_by_text("PREVIEW: nothing here is real")).to_be_visible()
    drafts = page.request.get(f"{base}/api/contents?limit=200").json()
    chosen = {}
    for row in drafts:
        if row["state"] in ("approved", "eligible"):
            chosen.setdefault(row["platform"], row["id"])
    assert set(chosen) == PLATFORMS
    assert page.request.get(f"{base}/api/today").ok  # its forecast is a program
    for content_id in chosen.values():
        answer = page.request.post(f"{base}/api/contents/{content_id}/publish", data={})
        assert answer.ok, answer.text()

    page.goto(f"{base}/pretend")
    posts = page.locator("#posts .item")
    expect(posts).to_have_count(len(PLATFORMS), timeout=20_000)
    shown = page.request.get(f"{base}/pretend/state").json()["posts"]
    assert {post["platform"] for post in shown} == PLATFORMS
    assert {post["language"] for post in shown if post["platform"] == "bluesky"} <= {
        "en",
        "tr",
    }
    # The pictures of the attempts stay in the preview's own folder.
    assert list((home / "sample" / "screenshots").iterdir())


def test_the_pretend_telegram_makes_a_note(
    page: Page, preview: tuple[str, Path]
) -> None:
    base, _ = preview
    page.goto(base)
    open_view(page, "Notes")
    page.get_by_role("button", name="Connect Telegram").click()
    with page.expect_popup() as opened:
        page.get_by_role("link", name="Open Telegram").click()
    phone = opened.value
    phone.get_by_role("button", name="Start").click()
    expect(phone.get_by_text(re.compile("^Connected"))).to_have_count(2)
    phone.get_by_label("Your message").fill("https://example.com/a")
    phone.get_by_role("button", name="Send", exact=True).click()
    expect(phone.get_by_text("Kept the link")).to_be_visible(timeout=15_000)
    phone.get_by_label("Your message").fill("Read this twice.")
    phone.get_by_role("button", name="Send", exact=True).click()
    expect(phone.get_by_text("Added to the note")).to_be_visible(timeout=15_000)
    open_view(page, "Today")
    open_view(page, "Notes")
    note = page.get_by_role("listitem").filter(has_text="Read this twice.")
    expect(note).to_contain_text("https://example.com/a")
