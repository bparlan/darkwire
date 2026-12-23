"""Use-case: the Brands page finds a typed handle and converts it to a token.

An idea that types ``@handle`` for a known brand is listed under "Typed by
hand"; "Use tokens" rewrites the base content with ``{{brand:key}}``. The
brand's missing handle on a targeted platform is marked "needed".
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e

TOPIC = "E2E typed brand handle"
BRAND = "e2etypedco"


def test_brands_page_converts_a_typed_handle(
    page: Page, dashboard_base_url: str
) -> None:
    api = dashboard_base_url
    page.request.post(
        f"{api}/api/brands", data={"key": BRAND, "display_name": "Typed Co"}
    )
    idea_id = page.request.post(
        f"{api}/api/ideas",
        data={
            "topic": TOPIC,
            "content": f"Hello @{BRAND} friends.",
            "platforms": ["bluesky"],
        },
    ).json()["idea_id"]

    page.goto(f"{api}/")
    open_view(page, "Brand Ledger")
    typed = page.get_by_role("region", name="Typed handles")
    expect(typed).to_contain_text(TOPIC)
    row = page.locator("#brands-tbody tr").filter(has_text="Typed Co")
    expect(row).to_contain_text("typed in 1")
    expect(row).to_contain_text("N/A")  # no handles: never tagged, hashtag instead

    typed.get_by_role("button", name=f"Use brand tokens in {TOPIC}").click()

    expect(page.get_by_role("region", name="Typed handles")).not_to_contain_text(TOPIC)
    expect(
        page.locator("#brands-tbody tr").filter(has_text="Typed Co")
    ).to_contain_text("in 1 idea")
    listed = page.request.get(f"{api}/api/ideas?q={TOPIC}").json()
    (idea,) = [row for row in listed if row["id"] == idea_id]
    assert idea["base_content"] == f"Hello {{{{brand:{BRAND}}}}} friends."
