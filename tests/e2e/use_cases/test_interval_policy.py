"""Use-case: per-idea interval policy survives form -> API -> rendered CADENCE.

The three observable surfaces a policy value can break on: the create form's
cadence fields reaching ``POST /api/ideas``, the interval-policy card's
``POST /api/ideas/{id}/policy`` round-trip, and the idea detail's ``Cadence``
entry rendered from the stored row on a fresh page load.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

pytestmark = pytest.mark.e2e

TOPIC = "E2E interval policy cadence"


def _output_json(log: Locator, key: str = "idea_id") -> Any:
    """Wait for the log to hold a JSON body, then return it parsed."""
    expect(log).to_contain_text(f'"{key}"')
    return json.loads(log.inner_text())


def _create_region(page: Page):
    return page.get_by_role("region", name="Create idea form")


def _ideas_list(page: Page):
    return page.get_by_role("region", name="Ideas list")


def _policy_output(page: Page):
    return page.get_by_role("log", name="Policy Output")


def _expand_idea(page: Page, idea_id: str) -> Locator:
    """Reload, then open the idea's detail row from the freshly rendered list."""
    page.reload()
    page.locator("#ideas-status").select_option("")
    page.get_by_role("button", name="Apply filters").click()
    disclosure = _ideas_list(page).get_by_role(
        "button", name=f"Toggle details for {TOPIC}", exact=True
    )
    expect(disclosure).to_be_visible()
    disclosure.click()
    detail = page.locator(f"#idea-detail-{idea_id}")
    expect(detail).to_be_visible()
    return detail


def test_create_and_policy_update_reach_the_detail_cadence(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")
    page.get_by_role("button", name="New idea", exact=True).click()

    create_region = _create_region(page)
    create_region.get_by_label("Topic", exact=True).fill(TOPIC)
    create_region.get_by_label("Content", exact=True).fill(
        "A launch note whose repeat window is decided at creation time."
    )
    create_region.get_by_role("checkbox", name="Mastodon", exact=True).check()
    create_region.locator("#cooldown-input").fill("24")
    create_region.locator("#lifetime-input").fill("7")

    with page.expect_response("**/api/ideas") as response_info:
        create_region.get_by_role("button", name="Create Idea button").click()
    create_response = response_info.value
    assert create_response.ok, f"HTTP {create_response.status}"
    idea_id = create_response.json()["idea_id"]

    create_json = create_response.json()
    assert create_json["cooldown_hours"] == 24
    assert create_json["lifetime_days"] == 7
    expect(create_region).to_be_hidden()
    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Settings", exact=True
    ).click()
    expect(page.locator("#policy-idea-id")).to_have_value(idea_id)

    page.locator("#policy-cooldown").fill("48")
    page.locator("#policy-lifetime").fill("3")
    with page.expect_response(f"**/api/ideas/{idea_id}/policy") as policy_info:
        page.locator("#policy-btn").click()
    policy_response = policy_info.value
    assert policy_response.ok, f"HTTP {policy_response.status}"

    policy_json = _output_json(_policy_output(page), key="id")
    assert policy_json["cooldown_hours"] == 48
    assert policy_json["lifetime_days"] == 3

    # A fresh load proves the policy was stored, not just echoed by the POST.
    detail = _expand_idea(page, idea_id)
    expect(
        detail.locator("dt").filter(has_text=re.compile(r"^Cadence$"))
    ).to_have_count(1)
    expect(
        detail.locator("dd").filter(has_text=re.compile(r"^every 48 h, 3 d$"))
    ).to_have_count(1)


def test_policy_card_reports_an_unknown_idea_id(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Settings", exact=True
    ).click()
    page.locator("#policy-idea-id").fill("e2e-idea-that-does-not-exist")
    page.locator("#policy-cooldown").fill("24")
    with page.expect_response(
        "**/api/ideas/e2e-idea-that-does-not-exist/policy"
    ) as response_info:
        page.locator("#policy-btn").click()
    assert response_info.value.status == 404

    policy_output = _policy_output(page)
    expect(policy_output).to_contain_text("Error:")
    expect(policy_output).to_contain_text("Idea not found")
