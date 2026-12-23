"""Use-case: images (M32S2). Attach a PNG on the idea, draft, write alt text
in Review, see the image check pass, approve. A file that is not an image is
refused with its reason."""

from __future__ import annotations

import io

import pytest
from PIL import Image
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (20, 140, 60)).save(out, "PNG")
    return out.getvalue()


def _idea(page: Page, base: str, topic: str) -> str:
    return page.request.post(
        f"{base}/api/ideas",
        data={"topic": topic, "content": "A picture post.", "platforms": ["mastodon"]},
    ).json()["idea_id"]


def _open_detail(page: Page, base: str, topic: str, idea_id: str):
    page.goto(f"{base}/#ideas")
    page.reload()  # the same address again does not load the page
    page.locator("#ideas-status").select_option("")
    page.get_by_role("button", name="Apply filters").click()
    page.get_by_role("region", name="Ideas list").get_by_role(
        "button", name=f"Toggle details for {topic}", exact=True
    ).click()
    return page.locator(f"#idea-detail-{idea_id}")


def test_attach_alt_text_and_approve(page: Page, dashboard_base_url: str) -> None:
    api = dashboard_base_url
    topic = "E2E image post"
    idea_id = _idea(page, api, topic)
    detail = _open_detail(page, api, topic, idea_id)

    with page.expect_response(f"**/api/ideas/{idea_id}/media"):
        detail.get_by_label(f"Attach image to {topic}").set_input_files(
            files=[{"name": "green.png", "mimeType": "image/png", "buffer": _png()}]
        )
    detail = page.locator(f"#idea-detail-{idea_id}")
    image = detail.get_by_role("region", name=f"Image of {topic}")
    expect(image.locator("img.media-preview")).to_be_visible()
    expect(image).to_contain_text("40×30")

    page.request.post(f"{api}/api/ideas/{idea_id}/platforms/mastodon/draft")
    detail = _open_detail(page, api, topic, idea_id)
    draft_card = detail.locator(".content-card")
    expect(draft_card.locator("img.media-thumb")).to_be_visible()
    expect(draft_card).to_contain_text("no approved alt text yet")

    page.get_by_role("button", name=f"Review the drafts for idea {topic}").click()
    view = page.get_by_role("region", name="Review view")
    group = view.get_by_role("region", name=f"Drafts for {topic}")
    card = group.locator(".review-card")
    expect(card.locator("img.media-thumb")).to_be_visible()
    expect(card).to_contain_text("The image has no alt text")
    expect(card).to_contain_text("Needs a look")

    card.get_by_label(f"Alt text for the image of {topic}", exact=True).fill(
        "A plain green rectangle."
    )
    card.get_by_role("button", name=f"Save alt text for the image of {topic}").click()
    expect(card).to_contain_text("Will be approved")
    expect(card.locator("img.media-thumb")).to_have_attribute(
        "alt", "A plain green rectangle."
    )

    group.get_by_role("button", name="Approve 1 post (Enter)").click()
    expect(group).to_have_count(0)
    rows = page.request.get(f"{api}/api/contents?q={topic}").json()
    assert {row["state"] for row in rows} <= {"approved", "eligible"}


def test_a_file_that_is_not_an_image_is_refused(
    page: Page, dashboard_base_url: str
) -> None:
    api = dashboard_base_url
    topic = "E2E image refused"
    idea_id = _idea(page, api, topic)
    detail = _open_detail(page, api, topic, idea_id)
    detail.get_by_label(f"Attach image to {topic}").set_input_files(
        files=[{"name": "notes.png", "mimeType": "image/png", "buffer": b"not a png"}]
    )
    dialog = page.get_by_role("dialog", name="Could not attach the image")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("not a readable image")


def test_removing_an_image_offers_to_unapprove_drafts_that_carry_it(
    page: Page, dashboard_base_url: str
) -> None:
    """Audit A5: an approved draft never keeps posting a removed image silently."""
    api = dashboard_base_url
    topic = "E2E image removed"
    idea_id = _idea(page, api, topic)
    detail = _open_detail(page, api, topic, idea_id)
    with page.expect_response(f"**/api/ideas/{idea_id}/media"):
        detail.get_by_label(f"Attach image to {topic}").set_input_files(
            files=[{"name": "green.png", "mimeType": "image/png", "buffer": _png()}]
        )
    media_id = page.request.get(f"{api}/api/ideas/{idea_id}/draft-images").json()[
        "idea_media_id"
    ]
    page.request.put(
        f"{api}/api/media/{media_id}/alt", data={"alt_text": "A green rectangle."}
    )
    page.request.post(f"{api}/api/ideas/{idea_id}/platforms/mastodon/draft")
    [draft] = page.request.get(f"{api}/api/ideas/{idea_id}/draft-images").json()[
        "drafts"
    ]
    page.request.post(f"{api}/api/contents/{draft['content_id']}/approve")

    detail = _open_detail(page, api, topic, idea_id)
    card = detail.locator(".content-card")
    expect(card).to_contain_text("Approved alt text: A green rectangle.")
    detail.get_by_role("button", name=f"Remove the image from {topic}").click()
    dialog = page.get_by_role("dialog", name="Approved drafts still post the old image")
    expect(dialog).to_contain_text("Mastodon")
    with page.expect_response(f"**/api/media/{media_id}/unapprove"):
        dialog.get_by_role("button", name="Unapprove them").click()
    after = page.request.get(f"{api}/api/ideas/{idea_id}/draft-images").json()
    assert after["drafts"][0]["approved_at"] is None
    detail = _open_detail(page, api, topic, idea_id)
    expect(detail.locator(".content-card")).to_contain_text(
        "the idea no longer has this image"
    )


def test_a_file_over_the_limit_is_refused_in_the_browser(
    page: Page, dashboard_base_url: str
) -> None:
    """Audit E1: the browser checks the size before reading the file."""
    api = dashboard_base_url
    topic = "E2E image too large"
    idea_id = _idea(page, api, topic)
    detail = _open_detail(page, api, topic, idea_id)
    uploads: list[str] = []
    page.on(
        "request",
        lambda request: (
            uploads.append(request.url)
            if request.url.endswith(f"/api/ideas/{idea_id}/media")
            else None
        ),
    )
    detail.get_by_label(f"Attach image to {topic}").set_input_files(
        files=[
            {
                "name": "huge.png",
                "mimeType": "image/png",
                "buffer": b"\0" * (20 * 1024 * 1024 + 1),
            }
        ]
    )
    dialog = page.get_by_role("dialog", name="Could not attach the image")
    expect(dialog).to_contain_text("the limit is 20 MB")
    assert uploads == []
