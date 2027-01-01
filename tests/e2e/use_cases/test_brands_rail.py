"""Use-case: the Brands rail surface, from navigation to stored draft text.

The Brands table is a matrix: rows are brands, columns are the connectable
platforms. Handle edits change what a *future* render will resolve; they never
rewrite a stored draft. These tests drive state through the public API, then
assert what the rail actually displays.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import APIResponse, Page, Route, expect

from use_cases.nav import open_view

pytestmark = pytest.mark.e2e

# The connectable platforms the rails table must expose, one column each.
CONNECTABLE_PLATFORMS = (
    "mastodon",
    "linkedin",
    "x",
    "threads",
    "bluesky",
    "facebook_pages",
    "farcaster",
    "nostr",
    "lens",
)


def _payload(response: APIResponse) -> Any:
    assert response.ok, f"HTTP {response.status}: {response.text()}"
    return response.json()


def _brands_view(page: Page):
    return page.get_by_role("region", name="Brand Ledger view")


def _brand_row(brands_view, key: str):
    return brands_view.get_by_role("row").filter(has_text=f"{{{{brand:{key}}}}}")


def _create_brand(
    page: Page,
    base_url: str,
    key: str,
    display_name: str | None = None,
    hashtag: str | None = None,
):
    payload: dict[str, Any] = {"key": key}
    if display_name is not None:
        payload["display_name"] = display_name
    if hashtag is not None:
        payload["hashtag"] = hashtag
    return _payload(page.request.post(f"{base_url}/api/brands", data=payload))


def test_brands_rail_navigates_to_the_brands_table(
    page: Page, dashboard_base_url: str
) -> None:
    page.goto(f"{dashboard_base_url}/")

    open_view(page, "Brand Ledger")

    brands_view = _brands_view(page)
    expect(brands_view).to_be_visible()
    expect(brands_view.get_by_role("table")).to_be_visible()
    expect(
        brands_view.get_by_role("columnheader", name="Brand", exact=True)
    ).to_be_visible()


def test_brand_table_has_one_column_per_connectable_platform_and_a_stale_chip(
    page: Page, dashboard_base_url: str
) -> None:
    missing_key = "e2e-brands-missing"
    fresh_key = "e2e-brands-fresh"
    _create_brand(page, dashboard_base_url, missing_key, "E2E Missing Handles")
    _create_brand(page, dashboard_base_url, fresh_key, "E2E Fresh Handles")
    # A manual re-check is the only way a brand becomes fresh; a new brand has
    # checked_at NULL and must stay stale until this call.
    _payload(page.request.post(f"{dashboard_base_url}/api/brands/{fresh_key}/recheck"))

    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Brand Ledger")
    brands_view = _brands_view(page)

    for column in (
        "Brand",
        "Baseline hashtag",
        *CONNECTABLE_PLATFORMS,
        "Checked",
        "Actions",
    ):
        expect(
            brands_view.get_by_role("columnheader", name=column, exact=True)
        ).to_be_visible()
    expect(brands_view.get_by_role("columnheader")).to_have_count(
        4 + len(CONNECTABLE_PLATFORMS)
    )

    missing_row = _brand_row(brands_view, missing_key)
    expect(missing_row).to_be_visible()
    expect(missing_row.locator("td.hashtag-cell .hashtag-name")).to_have_text(
        "#E2EMissingHandles"
    )
    expect(
        missing_row.get_by_role(
            "button", name=f"Edit {missing_key} baseline hashtag", exact=True
        )
    ).to_be_visible()
    handle_names = missing_row.locator("td.handle-cell .handle-name")
    expect(handle_names).to_have_count(len(CONNECTABLE_PLATFORMS))
    for index, platform in enumerate(CONNECTABLE_PLATFORMS):
        expect(
            missing_row.get_by_role(
                "button", name=f"Set {missing_key} {platform} handle", exact=True
            )
        ).to_be_visible()
        expect(handle_names.nth(index)).to_have_text("N/A")

    stale_chip = missing_row.locator(".chip.stale")
    expect(stale_chip).to_have_count(1)
    expect(stale_chip).to_have_text("stale")
    expect(missing_row).to_contain_text("never")

    fresh_row = _brand_row(brands_view, fresh_key)
    expect(fresh_row).to_be_visible()
    fresh_chip = fresh_row.locator(".chip.fresh")
    expect(fresh_chip).to_have_count(1)
    expect(fresh_chip).to_have_text("checked")
    expect(fresh_row.locator(".chip.stale")).to_have_count(0)
    expect(fresh_row).not_to_contain_text("never")


def test_brand_baseline_hashtag_edits_inline(
    page: Page, dashboard_base_url: str
) -> None:
    key = "e2e-brands-hashtag"
    _create_brand(page, dashboard_base_url, key, "E2E Hashtag", "#E2EStored")

    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Brand Ledger")
    brands_view = _brands_view(page)
    row = _brand_row(brands_view, key)
    hashtag = row.locator("td.hashtag-cell .hashtag-name")
    expect(hashtag).to_have_text("#E2EStored")

    row.get_by_role("button", name=f"Edit {key} baseline hashtag", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_label("Baseline hashtag").fill("#E2EEdited")
    dialog.get_by_role("button", name="Save hashtag", exact=True).click()
    expect(page.locator("#brand-status")).to_contain_text(
        f"Saved {key} baseline hashtag"
    )
    expect(
        _brand_row(brands_view, key).locator("td.hashtag-cell .hashtag-name")
    ).to_have_text("#E2EEdited")


def test_handle_links_show_the_handle_and_not_the_profile_url(
    page: Page, dashboard_base_url: str
) -> None:
    key = "e2e-brands-labels"
    _create_brand(page, dashboard_base_url, key, "E2E Handle Labels")
    handles = {
        "linkedin": "https://www.linkedin.com/in/bparlan/",
        "mastodon": "https://mastodon.social/@siyah",
        "x": "https://x.com/OpenAI",
    }
    for platform, url in handles.items():
        _payload(
            page.request.put(
                f"{dashboard_base_url}/api/brands/{key}/handles/{platform}",
                data={"username": url},
            )
        )

    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Brand Ledger")
    row = _brand_row(_brands_view(page), key)
    cells = row.locator("td.handle-cell")

    expectations = {
        "linkedin": ("bparlan", "https://www.linkedin.com/in/bparlan/"),
        "mastodon": (
            "@siyah",
            "https://mastodon.social/@siyah",
        ),
        "x": ("@OpenAI", "https://x.com/OpenAI"),
    }
    for platform, (label, href) in expectations.items():
        cell = cells.nth(CONNECTABLE_PLATFORMS.index(platform))
        link = cell.get_by_role("link")
        expect(link).to_have_text(label)
        expect(link).to_have_attribute("href", href)
        expect(link).to_have_attribute(
            "aria-label", f"{key} {platform} profile: {label}"
        )
        expect(cell.locator(".handle-name")).to_have_attribute("title", label)
        expect(link).not_to_have_text("https://")


def test_editing_a_legacy_url_handle_keeps_its_profile_link(
    page: Page, dashboard_base_url: str, dashboard_db_path: Path
) -> None:
    key = "e2e-brands-legacy-edit"
    legacy_url = "https://www.linkedin.com/in/bparlan/"
    _create_brand(page, dashboard_base_url, key, "E2E Legacy Handle Edit")
    # Databases written before URL normalization stored the raw URL in
    # username and left profile_url empty. Reproduce that row directly.
    with sqlite3.connect(dashboard_db_path) as conn:
        conn.execute(
            "INSERT INTO brand_handles (brand_key, platform, username, profile_url) "
            "VALUES (?, ?, ?, NULL)",
            (key, "linkedin", legacy_url),
        )

    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Brand Ledger")
    row = _brand_row(_brands_view(page), key)
    cell = row.locator("td.handle-cell").nth(CONNECTABLE_PLATFORMS.index("linkedin"))
    link = cell.get_by_role("link")
    expect(link).to_have_text("bparlan")
    expect(link).to_have_attribute("href", legacy_url)

    row.get_by_role("button", name=f"Edit {key} linkedin handle", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_label("Username").fill("bparlan")
    dialog.get_by_role("button", name="Save handle", exact=True).click()
    expect(page.locator("#brand-status")).to_contain_text(f"Saved {key}")

    page.reload()
    open_view(page, "Brand Ledger")
    row = _brand_row(_brands_view(page), key)
    cell = row.locator("td.handle-cell").nth(CONNECTABLE_PLATFORMS.index("linkedin"))
    link = cell.get_by_role("link")
    expect(link).to_have_text("bparlan")
    expect(link).to_have_attribute("href", legacy_url)


def test_archiving_removes_a_brand_until_include_archived_is_toggled(
    page: Page, dashboard_base_url: str
) -> None:
    key = "e2e-brands-archive"
    _create_brand(page, dashboard_base_url, key, "E2E Archived Brand")

    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Brand Ledger")
    brands_view = _brands_view(page)

    row = _brand_row(brands_view, key)
    expect(row).to_be_visible()
    row.get_by_role("button", name=f"Archive {key}", exact=True).click()
    expect(row).to_have_count(0)

    add_form = brands_view.get_by_role("group", name="Add brand")
    add_form.get_by_label("Include archived").check()
    add_form.get_by_role("button", name="Refresh Ledger", exact=True).click()

    expect(row).to_be_visible()
    expect(row.locator(".chip.paused")).to_have_text("archived")
    expect(
        row.get_by_role("button", name=f"Unarchive {key}", exact=True)
    ).to_be_visible()


def test_a_late_answer_does_not_show_a_brand_twice(
    page: Page, dashboard_base_url: str
) -> None:
    key = "e2e-brands-late"
    _create_brand(page, dashboard_base_url, key, "E2E Late Brand")
    held: list[Route] = []

    def answer(route: Route) -> None:
        if "include_archived=false" in route.request.url:
            held.append(route)  # the page's first read, still under way
            return
        route.continue_()

    page.route("**/api/brands?*", answer)
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "Brand Ledger")
    brands_view = _brands_view(page)
    add_form = brands_view.get_by_role("group", name="Add brand")
    add_form.get_by_label("Include archived").check()
    add_form.get_by_role("button", name="Refresh Ledger", exact=True).click()
    row = _brand_row(brands_view, key)
    expect(row).to_have_count(1)

    assert held
    for route in held:
        route.continue_()
    page.wait_for_load_state("networkidle")
    expect(row).to_have_count(1)


def test_handle_edit_keeps_stored_draft_text_until_an_explicit_rerender(
    page: Page, dashboard_base_url: str
) -> None:
    key = "e2e-brands-draft"
    old_handle = "e2e_old_handle"
    new_handle = "e2e_new_handle"
    first_body = f"Rail draft v1 mentions @{old_handle} verbatim."
    second_body = f"Rail draft v2 still mentions @{old_handle} verbatim."

    _create_brand(page, dashboard_base_url, key, "E2E Draft Brand")
    _payload(
        page.request.put(
            f"{dashboard_base_url}/api/brands/{key}/handles/mastodon",
            data={"username": old_handle},
        )
    )

    idea = _payload(
        page.request.post(
            f"{dashboard_base_url}/api/ideas",
            data={
                "topic": "E2E brand draft text",
                "content": "A launch note that names a brand.",
                "platforms": ["mastodon"],
            },
        )
    )
    idea_id = idea["idea_id"]
    contents_url = f"{dashboard_base_url}/api/contents/{idea_id}/mastodon"
    _payload(page.request.put(contents_url, data={"body": first_body}))
    _payload(page.request.put(contents_url, data={"body": second_body}))

    variants_url = f"{contents_url}/variants"
    before = [
        (row["spec_id"], row["body"])
        for row in _payload(page.request.get(variants_url))
    ]
    assert len(before) == 2
    assert {body for _, body in before} == {first_body, second_body}

    updated = _payload(
        page.request.put(
            f"{dashboard_base_url}/api/brands/{key}/handles/mastodon",
            data={"username": new_handle},
        )
    )
    assert updated["handles"]["mastodon"]["username"] == new_handle

    after = [
        (row["spec_id"], row["body"])
        for row in _payload(page.request.get(variants_url))
    ]
    assert after == before

    # All drafts must still show the text rendered from the old
    # handle; only an explicit re-render appends the new one.
    page.goto(f"{dashboard_base_url}/")
    open_view(page, "All drafts")
    contents_view = page.get_by_role("region", name="All drafts view")
    row = contents_view.get_by_role("row").filter(has_text="E2E brand draft text")
    expect(row).to_be_visible()
    expect(row).not_to_contain_text(new_handle)
    toggle = row.locator("[data-content-toggle]")
    detail_id = toggle.get_attribute("aria-controls")
    assert detail_id
    toggle.click()
    detail = contents_view.locator(f"#{detail_id}")
    expect(detail).to_be_visible()
    expect(detail).to_contain_text(second_body)
    expect(detail).not_to_contain_text(new_handle)

    detail.get_by_role(
        "button",
        name=f"List stored versions for the mastodon draft of {idea_id}",
        exact=True,
    ).click()
    versions = detail.locator(".variant-list")
    expect(versions).to_be_visible()
    for spec_id, body in before:
        expect(versions).to_contain_text(spec_id)
        expect(versions).to_contain_text(body)
    expect(versions).not_to_contain_text(new_handle)

    # Listing versions is read-only: no new spec row appeared.
    final = [
        (row["spec_id"], row["body"])
        for row in _payload(page.request.get(variants_url))
    ]
    assert final == before
