"""Use-case: accept a suggestion card from the Suggestions view (M29S1)."""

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
HANDLE = "@e2e-suggested@social.example"


def _seed_card(base_url: str) -> int:
    port = urlsplit(base_url).port
    db = REPO_ROOT / "runtime" / "tmp" / f"e2e-{port}.db"
    card_input = {
        "key": "e2e-suggested",
        "display_name": "E2E Suggested",
        "platform": "mastodon",
        "username": HANDLE,
    }
    evidence = {
        "mentions": 4,
        "examples": [
            {
                "platform": "mastodon",
                "url": "https://social.example/@me/1",
                "posted_at": "2026-12-18T09:15:00+00:00",
                "text": f"Thanks {HANDLE} for the help",
            }
        ],
    }
    with sqlite3.connect(db) as conn:
        card_id = conn.execute(
            "INSERT INTO suggestions (key, rule, platform, title, detail, action, "
            "input, evidence, score, input_hash, status, created_at, updated_at) "
            "VALUES (?, 'brand', 'mastodon', ?, ?, 'brands.add', ?, ?, 20, 'h', "
            "'open', '2026-12-20T08:00:00+00:00', '2026-12-20T08:00:00+00:00')",
            (
                f"brand:mastodon:{HANDLE[1:]}",
                f"Add {HANDLE} to your brands?",
                f"You mentioned {HANDLE} in 4 posts on Mastodon in the last 90 days.",
                json.dumps(card_input),
                json.dumps(evidence),
            ),
        ).lastrowid
    assert card_id is not None
    return int(card_id)


def test_accept_a_brand_suggestion(page: Page, dashboard_base_url: str) -> None:
    card_id = _seed_card(dashboard_base_url)

    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Suggestions")
    view = page.get_by_role("region", name="Suggestions view")
    card = view.locator(f'.suggestion[data-card-id="{card_id}"]')
    expect(card).to_contain_text(f"Add {HANDLE} to your brands?")
    expect(card).to_contain_text("to brand “E2E Suggested”")
    card.get_by_text("Why").click()
    expect(card).to_contain_text("Mentioned in 4 posts")
    expect(card.get_by_role("link", name="open")).to_have_attribute(
        "rel", "noopener noreferrer"
    )

    card.get_by_role("button", name="Accept").click()
    expect(view.locator("#suggestions-summary")).to_contain_text("Done:")
    expect(card).to_be_hidden()

    brand = page.request.get(f"{dashboard_base_url}/api/brands").json()
    found = {b["key"]: b for b in brand}
    assert found["e2e-suggested"]["handles"]["mastodon"]["username"] == HANDLE


def test_the_setup_strip_names_what_each_step_unlocks(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Suggestions")
    view = page.get_by_role("region", name="Suggestions view")
    line = view.locator('.progress-line[data-platform="mastodon"]')
    expect(line).to_contain_text("Mastodon")
    expect(line).to_contain_text("First post confirmed")
    expect(line).to_contain_text("Next:")
    # A platform that is off has no steps, only its name and whether it is connected.
    expect(view.locator('.progress-line[data-platform="lens"]')).to_have_count(0)
    off = view.locator(".progress-off", has_text="Turned off and not connected")
    expect(off).to_contain_text("Lens")
    expect(view.get_by_role("table", name="Scorecard")).to_be_visible()
