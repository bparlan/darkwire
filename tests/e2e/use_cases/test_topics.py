"""Use-case: browse a research run, use a topic for an idea, queue research.

The e2e server has no network and no worker, so a finished run is written
straight into its database; "Research now" then only queues a run.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e

REPO_ROOT = Path(__file__).resolve().parents[3]
TITLE = "E2E topic: open synths"


def _seed_run(base_url: str) -> int:
    port = urlsplit(base_url).port
    db = REPO_ROOT / "runtime" / "tmp" / f"e2e-{port}.db"
    with sqlite3.connect(db) as conn:
        run_id = conn.execute(
            "INSERT INTO research_runs (created_at, started_at, finished_at, status, "
            "method, source_stats) VALUES (?, ?, ?, 'done', 'model', ?)",
            (
                "2026-12-17T08:00:00+00:00",
                "2026-12-17T08:00:01+00:00",
                "2026-12-17T08:00:09+00:00",
                json.dumps({"sources": {"hacker_news": {"ok": True, "items": 1}}}),
            ),
        ).lastrowid
        item_id = conn.execute(
            "INSERT INTO research_items (run_id, source, url, title, snippet, signal, "
            "rank) VALUES (?, 'hacker_news', 'https://synth.example.com/', "
            "'Open synths ship', '40 comments', 250, 1)",
            (run_id,),
        ).lastrowid
        conn.execute(
            "INSERT INTO topics (run_id, title, context, tags, item_ids) "
            "VALUES (?, ?, 'Two open synths shipped this week.', '[\"synths\"]', ?)",
            (run_id, TITLE, json.dumps([item_id])),
        )
    assert run_id is not None
    return int(run_id)


def test_use_a_topic_for_a_new_idea(page: Page, dashboard_base_url: str) -> None:
    api = dashboard_base_url
    run_id = _seed_run(api)

    page.goto(f"{api}/")
    open_view(page, "Topics")
    view = page.get_by_role("region", name="Topics view")
    view.locator(f'.research-run[data-run-id="{run_id}"]').click()
    card = view.locator(".topic-card", has_text=TITLE)
    expect(card).to_contain_text("Two open synths shipped this week.")
    expect(card).to_contain_text("#synths")
    expect(card).to_contain_text("250 points")
    source = card.get_by_role("link", name="Open synths ship")
    expect(source).to_have_attribute("rel", "noopener noreferrer")

    card.get_by_role("button", name=f"Use topic {TITLE}").click()
    dialog = page.locator("#idea-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.locator("#topic-input")).to_have_value(TITLE)
    expect(dialog.locator("#content-input")).to_have_value(
        "Your take: \n\nTwo open synths shipped this week.\n"
        "Source: https://synth.example.com/"
    )
    expect(dialog.locator("#idea-from-topic")).to_contain_text(TITLE)
    dialog.get_by_role("checkbox", name="Mastodon", exact=True).check()
    dialog.get_by_role("button", name="Create Idea button").click()
    expect(dialog).to_be_hidden()

    ideas = page.request.get(f"{api}/api/ideas", params={"q": TITLE}).json()
    assert [idea["source_topic_id"] for idea in ideas] == [
        page.request.get(f"{api}/api/research/runs/{run_id}").json()["topics"][0]["id"]
    ]
    assert ideas[0]["kind"] == "one_shot"

    open_view(page, "Topics")
    view.locator(f'.research-run[data-run-id="{run_id}"]').click()
    expect(view.locator(".topic-card", has_text=TITLE)).to_contain_text(
        "used in 1 idea"
    )


def test_research_now_queues_a_run(page: Page, dashboard_base_url: str) -> None:
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Topics")
    button = page.get_by_role("button", name="Research now")
    button.click()
    summary = page.locator("#topics-summary")
    expect(summary).to_contain_text("queued")
    expect(summary).to_contain_text("background worker is not running")
    expect(button).to_be_disabled()
    expect(page.locator("#topics-list")).to_contain_text(
        "Waiting for the background worker"
    )
