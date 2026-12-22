"""Use-case: the Timeline (P5.4) shows the past and the forecast side by side.

The E2E server has no sessions, so the forecast is empty and says why.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_the_timeline_shows_past_and_forecast(page: Page, dashboard_base_url: str):
    page.goto(f"{dashboard_base_url}/")
    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Timeline", exact=True
    ).click()
    view = page.get_by_role("region", name="Timeline view")

    expect(view.get_by_role("status")).to_contain_text("forecast for the next 7")
    expect(view.get_by_role("region", name="Past events")).to_be_visible()
    forecast = view.get_by_role("region", name="Forecast")
    expect(forecast).to_contain_text("Now ·")
    expect(forecast).to_contain_text("Nothing would post")
    expect(view).to_contain_text("Forecast assumes the app runs throughout")

    view.get_by_label("Span").select_option("14")
    expect(view.get_by_role("status")).to_contain_text("forecast for the next 14")


def test_each_platform_row_starts_with_its_icon(page: Page, dashboard_base_url: str):
    page.route(
        "**/api/timeline?*",
        lambda route: route.fulfill(
            json={
                "days": 7,
                "past": [
                    {
                        "ts": "2026-12-22T10:00:00+00:00",
                        "kind": "publish.published",
                        "platform": "farcaster",
                        "summary": "a post was published",
                        "data": {},
                    },
                    {
                        "ts": "2026-12-22T09:00:00+00:00",
                        "kind": "scheduler.woke",
                        "platform": None,
                        "summary": "the computer woke up",
                        "data": {},
                    },
                ],
                "forecast": {
                    "timezone": "UTC",
                    "scheduler_mode": "dry",
                    "publish_enabled": True,
                    "days": 7,
                    "assumes": "nothing changes",
                    "windows": "09:00-21:00",
                    "start": "2026-12-22T12:00:00+00:00",
                    "picks": [
                        {
                            "at": "2026-12-23T10:00:00+00:00",
                            "platform": "nostr",
                            "idea_topic": "Launch",
                            "idea_id": "i1",
                            "excerpt": "Hello",
                            "overdue_days": None,
                        }
                    ],
                },
            }
        ),
    )
    page.goto(f"{dashboard_base_url}/")
    page.get_by_role("navigation", name="Main navigation").get_by_role(
        "button", name="Timeline", exact=True
    ).click()

    past = page.get_by_role("region", name="Past events").get_by_role("listitem")
    expect(past.nth(0).locator("svg.platform-icon")).to_have_count(1)
    expect(past.nth(0)).to_contain_text("Farcaster")  # for screen readers
    expect(past.nth(1).locator("svg.platform-icon")).to_have_count(0)
    forecast = page.get_by_role("region", name="Forecast").get_by_role("listitem")
    expect(forecast.locator("svg.platform-icon")).to_have_count(1)
