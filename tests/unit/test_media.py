"""M32S1: images. Ingest, fit, drafts carry the idea's image, the review
check, approval with alt text, holds in the schedule and preflight, the
delegation exclusion, and alt-text drafts."""

from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest
from PIL import Image

from autonomedia import actions, review, scheduler
from autonomedia.actions import ActionError, catalog
from autonomedia.core import events, first_post
from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    ImageNeedsAltText,
    approve_content,
    approve_latest_contents_for_idea,
    get_content,
    get_idea,
    get_media,
    init_db,
    mark_auto_approved,
    save_content,
    store_idea,
)
from autonomedia.media import alt, files, gate
from autonomedia.media.fit import FitError, fit
from autonomedia.media.limits import JPEG, MB, PLATFORM_LIMITS, PNG, Limits
from autonomedia.progress import delegation
from autonomedia.publish import preflight

GPS_IFD = 0x8825
MAKE = 0x010F
ORIENTATION = 0x0112


@pytest.fixture(autouse=True)
def _db():
    init_db()


def _jpeg(size=(64, 48), *, gps: bool = False, color=(200, 30, 30)) -> bytes:
    image = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[MAKE] = "TestCam"
    exif[ORIENTATION] = 6  # rotated 90 degrees: stored upright after ingest
    if gps:
        exif[GPS_IFD] = {1: "N", 2: (52.0, 22.0, 1.0), 3: "E", 4: (4.0, 53.0, 2.0)}
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif.tobytes())
    return out.getvalue()


def _png_alpha(size=(40, 40)) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", size, (0, 0, 255, 128)).save(out, "PNG")
    return out.getvalue()


def _noise(size: tuple[int, int]) -> bytes:
    """A photo-like image that does not compress well."""
    image = Image.effect_noise(size, 80).convert("RGB")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=98)
    return out.getvalue()


def _attach(idea_id: str, data: bytes) -> dict:
    return actions.run(
        "media.attach",
        {"idea_id": idea_id, "data_base64": base64.b64encode(data).decode()},
        origin="operator",
    )


def _idea_with_image(alt_text: str = "") -> tuple[str, str]:
    idea = store_idea("Photo", "A photo post.", ["mastodon"])
    media_id = _attach(idea, _jpeg())["media"]["id"]
    if alt_text:
        actions.run(
            "media.set_alt",
            {"media_id": media_id, "alt_text": alt_text},
            origin="operator",
        )
    return idea, media_id


# --- ingest ------------------------------------------------------------------------
def test_ingest_strips_exif_and_gps_and_turns_the_image_upright():
    row = files.ingest(_jpeg(gps=True))
    stored = Path(row["path"])
    assert stored.parent == settings.media_dir
    assert settings.media_dir.is_relative_to(settings.db_path.parent)
    with Image.open(stored) as image:
        exif = image.getexif()
        assert MAKE not in exif and ORIENTATION not in exif
        assert not exif.get_ifd(GPS_IFD)
        assert image.size == (48, 64)  # orientation 6 applied
    assert (row["width"], row["height"], row["mime"]) == (48, 64, JPEG)
    assert b"TestCam" not in stored.read_bytes()


def test_the_same_image_gives_the_same_row():
    first = files.ingest(_jpeg())
    again = files.ingest(_jpeg())
    assert first["id"] == again["id"]
    assert len(list(settings.media_dir.glob("*.jpg"))) == 1


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"", "empty"),
        (b"not an image at all", "not a readable image"),
    ],
)
def test_ingest_refuses_what_is_not_an_image(data, reason):
    with pytest.raises(files.MediaRefused, match=reason):
        files.ingest(data)


def test_ingest_refuses_other_formats_and_oversized_files(monkeypatch):
    gif = io.BytesIO()
    Image.new("RGB", (10, 10)).save(gif, "GIF")
    with pytest.raises(files.MediaRefused, match="GIF is not accepted"):
        files.ingest(gif.getvalue())
    monkeypatch.setattr(files, "MAX_SOURCE_BYTES", 100)
    with pytest.raises(files.MediaRefused, match="the limit is"):
        files.ingest(_jpeg())
    monkeypatch.setattr(files, "MAX_SOURCE_BYTES", 20 * MB)
    monkeypatch.setattr(files, "MAX_PIXELS", 100)
    with pytest.raises(files.MediaRefused, match="megapixels"):
        files.ingest(_jpeg())


def test_attach_by_path_and_refusals_through_the_action(tmp_path):
    idea = store_idea("Photo", "Body.", ["mastodon"])
    picture = tmp_path / "picture.jpg"
    picture.write_bytes(_jpeg())
    result = actions.run(
        "media.attach", {"idea_id": idea, "path": str(picture)}, origin="operator"
    )
    assert "path" not in result["media"]
    assert get_idea(idea)["media_id"] == result["media"]["id"]
    assert events.recent(5, kinds=["media.attached"], idea_id=idea)

    with pytest.raises(ActionError, match="exactly one"):
        actions.run("media.attach", {"idea_id": idea}, origin="operator")
    with pytest.raises(ActionError, match="no idea"):
        actions.run(
            "media.attach", {"idea_id": "nope", "path": str(picture)}, origin="operator"
        )


def test_a_path_is_operator_only_and_every_path_refusal_reads_the_same(tmp_path):
    """Audit C1: agents and chat send bytes; no existence oracle for a path."""
    idea = store_idea("Photo", "Body.", ["mastodon"])
    picture = tmp_path / "picture.jpg"
    picture.write_bytes(_jpeg())
    for origin in ("agent", "chat"):
        with pytest.raises(ActionError, match="operator only") as refused:
            actions.run(
                "media.attach", {"idea_id": idea, "path": str(picture)}, origin=origin
            )
        assert refused.value.code == "refused"
    assert get_idea(idea)["media_id"] is None

    text = tmp_path / "notes.txt"
    text.write_text("hello")
    gif = tmp_path / "anim.gif"
    Image.new("RGB", (10, 10)).save(gif, "GIF")
    answers = set()
    for path in (tmp_path / "absent.jpg", text, gif, tmp_path):
        with pytest.raises(ActionError) as refused:
            actions.run(
                "media.attach", {"idea_id": idea, "path": str(path)}, origin="operator"
            )
        answers.add((refused.value.code, refused.value.message))
    assert answers == {("invalid", catalog.PATH_REFUSAL)}

    # Bytes still work for an agent.
    attached = actions.run(
        "media.attach",
        {"idea_id": idea, "data_base64": base64.b64encode(_jpeg()).decode()},
        origin="agent",
    )
    assert get_idea(idea)["media_id"] == attached["media"]["id"]


def test_an_oversized_upload_is_refused_before_it_is_decoded(monkeypatch):
    """Audit E1: the base64 length alone refuses it."""
    assert files.MAX_BASE64_CHARS >= files.MAX_SOURCE_BYTES * 4 // 3
    idea = store_idea("Photo", "Body.", ["mastodon"])
    monkeypatch.setattr(files, "MAX_BASE64_CHARS", 16)
    decoded: list[str] = []
    monkeypatch.setattr(base64, "b64decode", lambda *a, **k: decoded.append("x") or b"")
    with pytest.raises(ActionError, match="larger than") as refused:
        actions.run(
            "media.attach", {"idea_id": idea, "data_base64": "A" * 20}, origin="agent"
        )
    assert refused.value.code == "invalid" and decoded == []


# --- fit ---------------------------------------------------------------------------
def test_fit_leaves_an_image_that_already_fits():
    data = _jpeg()
    fitted = fit(data, PLATFORM_LIMITS["mastodon"])
    assert fitted.data == data and fitted.mime == JPEG


def test_fit_brings_a_large_image_within_bytes_and_edge():
    data = _noise((1600, 1200))
    limits = Limits(120_000, 1000, frozenset({JPEG}))
    fitted = fit(data, limits)
    assert len(fitted.data) <= limits.max_bytes
    assert max(fitted.width, fitted.height) <= 1000
    with Image.open(io.BytesIO(fitted.data)) as image:
        assert image.format == "JPEG"


def test_fit_keeps_transparency_where_png_is_allowed_and_flattens_otherwise():
    data = _png_alpha((3000, 3000))
    kept = fit(data, Limits(5 * MB, 1000, frozenset({JPEG, PNG})))
    assert kept.mime == PNG and max(kept.width, kept.height) == 1000
    flat = fit(data, Limits(5 * MB, 1000, frozenset({JPEG})))
    assert flat.mime == JPEG


def test_fit_refuses_what_cannot_fit():
    with pytest.raises(FitError, match="cannot fit"):
        fit(_noise((800, 800)), Limits(200, 4096, frozenset({JPEG})))


def test_every_platform_has_limits():
    from autonomedia.core.config.platforms import PLATFORM_META

    assert set(PLATFORM_LIMITS) == set(PLATFORM_META)


# --- drafts carry the image ----------------------------------------------------------
def test_drafts_written_after_attaching_carry_the_image_and_earlier_ones_do_not():
    idea = store_idea("Photo", "Body.", ["mastodon"])
    before = save_content(idea, "mastodon", "Before the image.")
    media_id = _attach(idea, _jpeg())["media"]["id"]
    after = save_content(idea, "mastodon", "After the image.")
    assert before["media_id"] is None
    assert after["media_id"] == media_id
    assert get_content(after["id"])["media_id"] == media_id

    actions.run("media.detach", {"idea_id": idea}, origin="operator")
    assert get_idea(idea)["media_id"] is None
    assert get_content(after["id"])["media_id"] == media_id  # forward-looking
    assert save_content(idea, "mastodon", "Text only again.")["media_id"] is None


# --- review check and approval --------------------------------------------------------
def _queued(idea: str) -> dict:
    return next(item for item in review.queue(idea))


def test_the_image_check_needs_alt_text_and_text_drafts_get_no_new_check():
    plain = store_idea("Plain", "Body.", ["mastodon"])
    save_content(plain, "mastodon", "Just text.")
    plain_item = _queued(plain)
    assert "image" not in [c["name"] for c in plain_item["checks"]]
    assert plain_item["media"] is None

    idea, media_id = _idea_with_image()
    save_content(idea, "mastodon", "With a picture.")
    item = _queued(idea)
    image_check = next(c for c in item["checks"] if c["name"] == "image")
    assert image_check["ok"] is False and not item["ok"]
    assert item["media"]["id"] == media_id

    actions.run(
        "media.set_alt",
        {"media_id": media_id, "alt_text": "A red square."},
        origin="operator",
    )
    item = _queued(idea)
    assert next(c for c in item["checks"] if c["name"] == "image")["ok"] is True
    assert item["media"]["alt_text"] == "A red square."


def test_approval_needs_alt_text_and_copies_it():
    idea, media_id = _idea_with_image()
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    with pytest.raises(ImageNeedsAltText):
        approve_content(content)
    with pytest.raises(ActionError, match="alt text"):
        actions.run("drafts.approve", {"content_id": content}, origin="operator")
    assert get_content(content)["approved_at"] is None

    actions.run(
        "media.set_alt",
        {"media_id": media_id, "alt_text": "First text."},
        origin="operator",
    )
    approve_content(content)
    assert get_content(content)["media_alt"] == "First text."

    # Later alt text does not change what was approved.
    actions.run(
        "media.set_alt",
        {"media_id": media_id, "alt_text": "Second text."},
        origin="operator",
    )
    assert get_content(content)["media_alt"] == "First text."
    assert get_media(media_id)["alt_text"] == "Second text."


def test_bulk_approval_skips_a_draft_whose_image_has_no_alt_text():
    idea, _ = _idea_with_image()
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    result = approve_latest_contents_for_idea(idea)
    assert [row["id"] for row in result["skipped"]] == [content]
    assert review.approve_passing(idea)["approved"] == []
    assert get_content(content)["approved_at"] is None


def test_alt_text_length_and_origin():
    _, media_id = _idea_with_image()
    with pytest.raises(ActionError, match="limit"):
        actions.run(
            "media.set_alt",
            {"media_id": media_id, "alt_text": "x" * (alt.ALT_MAX_CHARS + 1)},
            origin="operator",
        )
    saved = actions.run(
        "media.set_alt",
        {"media_id": media_id, "alt_text": "  A  dog. ", "drafted_by_ai": True},
        origin="operator",
    )
    assert saved["media"]["alt_text"] == "A dog."
    # Audit C5: the operator kept an AI draft; the event says the model wrote it.
    assert saved["media"]["alt_origin"] == "operator"
    event = events.recent(1, kinds=["media.alt_set"])[0]
    assert event["data"]["drafted_by_ai"] is True
    agent = actions.run(
        "media.set_alt", {"media_id": media_id, "alt_text": "A cat."}, origin="agent"
    )
    assert agent["media"]["alt_origin"] == "agent"


def test_only_the_operator_labels_alt_text_ai_written_and_none_may_blank_it():
    """Audit C5."""
    from autonomedia.core.database import set_media_alt
    from autonomedia.core.origin import ORIGINS

    _, media_id = _idea_with_image("A dog.")
    for origin in ("agent", "chat"):
        with pytest.raises(ActionError, match="operator only"):
            actions.run(
                "media.set_alt",
                {"media_id": media_id, "alt_text": "A cat.", "drafted_by_ai": True},
                origin=origin,
            )
    for blank in ("", "   "):
        with pytest.raises(ActionError, match="empty"):
            actions.run(
                "media.set_alt",
                {"media_id": media_id, "alt_text": blank},
                origin="agent",
            )
    assert get_media(media_id)["alt_text"] == "A dog."
    with pytest.raises(ValueError, match="unknown"):
        set_media_alt(media_id, "A cat.", "ai")
    assert get_media(media_id)["alt_origin"] in ORIGINS


def test_agents_cannot_approve_a_draft_with_an_image():
    idea, _ = _idea_with_image("A red square.")
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    with pytest.raises(ActionError, match="permission"):
        actions.run("drafts.approve", {"content_id": content}, origin="agent")


# --- holds ---------------------------------------------------------------------------
def _held(content: str) -> str:
    row = next(
        r
        for r in scheduler.schedule_view(check_session=False)["rows"]
        if r["content_id"] == content
    )
    return " ".join(row["blocks"])


def test_a_draft_with_an_image_is_held_where_no_upload_route_exists(monkeypatch):
    monkeypatch.setattr(gate, "IMAGE_PLATFORMS", frozenset({"mastodon"}))
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", "threads")
    idea = store_idea("Photo", "A photo post.", ["threads"])
    media_id = _attach(idea, _jpeg())["media"]["id"]
    actions.run(
        "media.set_alt",
        {"media_id": media_id, "alt_text": "A red square."},
        origin="operator",
    )
    content = save_content(idea, "threads", "With a picture.")["id"]
    approve_content(content)
    assert "images are not yet supported on threads" in _held(content)
    with pytest.raises(preflight.PublishConflict, match="images are not yet supported"):
        preflight.check_publish_ready(content)


def test_an_image_platform_on_the_browser_route_is_held_until_switched_to_the_api(
    monkeypatch,
):
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    registry.save({"api_platforms": []})
    idea, _ = _idea_with_image("A red square.")
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    approve_content(content)
    assert "images post only through mastodon's API" in _held(content)
    registry.save({"api_platforms": ["mastodon"]})
    assert "image" not in _held(content)


def test_the_gate_names_missing_approved_alt_text_and_passes_text_drafts(monkeypatch):
    assert gate.media_blocker({"platform": "mastodon", "media_id": None}) is None
    _, media_id = _idea_with_image()
    held = {"platform": "mastodon", "media_id": media_id, "media_alt": ""}
    assert gate.media_blocker(held) == gate.NO_ALT_REASON
    assert (
        gate.media_blocker({**held, "platform": "lens", "media_alt": "A dog."}) is None
    )
    from autonomedia.core.config.platforms import PLATFORM_META

    assert set(PLATFORM_META) == gate.IMAGE_PLATFORMS  # every platform since M34S2


def test_hosted_platforms_need_a_blossom_host_and_a_nostr_key(monkeypatch):
    from autonomedia.apis import nostr

    _, media_id = _idea_with_image()
    held = {"platform": "farcaster", "media_id": media_id, "media_alt": "A dog."}
    monkeypatch.setenv("NOSTR_SECRET_KEY", (bytes(31) + b"\x01").hex())
    assert gate.media_blocker(held) is None
    monkeypatch.delenv("NOSTR_SECRET_KEY")
    monkeypatch.setattr(nostr, "remote_signer", lambda: None)
    assert "hosted on Blossom: connect Nostr" in gate.media_blocker(held)


def test_auto_approval_never_takes_a_draft_with_an_image(monkeypatch):
    monkeypatch.setattr(first_post, "confirmed", lambda platform: {"confirmed_at": "x"})
    idea, _ = _idea_with_image("A red square.")
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    assert mark_auto_approved(content, "2999-01-01T00:00:00+00:00") is None
    assert delegation.excluded(_queued(idea)) == (
        "drafts with an image always wait for the operator"
    )


# --- alt-text drafts ------------------------------------------------------------------
def test_ai_alt_text_is_off_without_a_vision_model():
    _, media_id = _idea_with_image()
    assert (
        actions.run("media.show", {"media_id": media_id}, origin="operator")["ai_alt"]
        is False
    )
    with pytest.raises(ActionError, match="alt-text model"):
        actions.run("media.draft_alt", {"media_id": media_id}, origin="operator")


def test_ai_alt_text_is_proposed_not_saved(monkeypatch):
    from autonomedia.ai import freellmapi

    registry.save({"freellmapi_vision_model": "vision-test"})
    monkeypatch.setattr(freellmapi, "enabled", lambda: True)
    seen: dict = {}

    async def fake_describe(data_url, prompt, *, max_tokens, timeout_seconds):
        seen["url"] = data_url
        return '"A red   square on white."'

    monkeypatch.setattr(freellmapi, "describe_image", fake_describe)
    _, media_id = _idea_with_image()
    result = actions.run("media.draft_alt", {"media_id": media_id}, origin="operator")
    assert result == {
        "media_id": media_id,
        "alt_text": "A red square on white.",
        "saved": False,
    }
    assert seen["url"].startswith("data:image/jpeg;base64,")
    assert get_media(media_id)["alt_text"] == ""


# --- publish carries the image (M33) ------------------------------------------------
def test_publish_hands_the_stored_image_and_approved_alt_to_the_client(monkeypatch):
    from autonomedia import apis
    from autonomedia.publish import run

    registry.save({"api_platforms": ["mastodon"]})
    idea, media_id = _idea_with_image("A red square.")
    content = get_content(save_content(idea, "mastodon", "With a picture.")["id"])
    approve_content(content["id"])
    content = get_content(content["id"])
    image = run.draft_image(content)
    assert isinstance(image, apis.Image)
    assert image.alt == "A red square." and image.mime == JPEG
    assert image.data == Path(get_media(media_id)["path"]).read_bytes()
    assert run.draft_image({"media_id": None}) is None

    Path(get_media(media_id)["path"]).unlink()
    with pytest.raises(FileNotFoundError, match="missing"):
        run.draft_image(content)


# --- audit v3.0 A6, D4 ------------------------------------------------------------
def test_bulk_approval_leaves_a_passing_image_draft_for_its_own_look():
    idea, _ = _idea_with_image("A red square.")
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    assert _queued(idea)["ok"] is True

    result = review.approve_passing(idea)

    assert result["approved"] == []
    assert [(row["id"], row["reason"]) for row in result["skipped"]] == [
        (content, review.IMAGE_NEEDS_A_LOOK)
    ]
    assert get_content(content)["approved_at"] is None


def test_bulk_approval_carries_on_past_a_failing_draft(monkeypatch):
    first = store_idea("One", "Body.", ["mastodon", "bluesky"])
    save_content(first, "mastodon", "Text one.")
    save_content(first, "bluesky", "Text two.")
    items = review.queue(first)
    broken, gone = items[0]["id"], items[1]["id"]
    real = review.approve_content

    def flaky(content_id):
        if content_id == broken:
            raise ImageNeedsAltText("alt text was cleared")
        if content_id == gone:
            return None
        return real(content_id)

    monkeypatch.setattr(review, "approve_content", flaky)
    result = review.approve_each(items)

    assert result["approved"] == []
    reasons = {row["id"]: row["reason"] for row in result["skipped"]}
    assert reasons == {
        broken: "alt text was cleared",
        gone: "the draft no longer exists",
    }


def test_an_operator_edit_keeps_the_image_of_the_draft_it_replaces():
    idea, media_id = _idea_with_image("A red square.")
    first = save_content(idea, "mastodon", "With a picture.")
    actions.run("media.detach", {"idea_id": idea}, origin="operator")

    edited = save_content(
        idea, "mastodon", "Edited words.", provider="operator", model="operator"
    )

    assert first["media_id"] == media_id
    assert edited["media_id"] == media_id
    assert get_content(edited["id"])["media_id"] == media_id
    # A regenerated draft follows the idea, which has no image now.
    assert save_content(idea, "mastodon", "Regenerated.")["media_id"] is None


# --- audit v3.0 fixes ----------------------------------------------------------------
def _opaque_rgba_png(size: tuple[int, int]) -> bytes:
    """A smooth, fully opaque RGBA screenshot-like image."""
    gradient = Image.linear_gradient("L").resize(size)
    image = Image.merge(
        "RGBA", (gradient, gradient, gradient, Image.new("L", size, 255))
    )
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_a_fully_opaque_rgba_image_goes_as_a_full_size_jpeg():
    """Audit D2: alpha counts only when some pixel is not opaque."""
    data = _opaque_rgba_png((3000, 2000))
    fitted = fit(data, PLATFORM_LIMITS["bluesky"])
    assert fitted.mime == JPEG
    assert max(fitted.width, fitted.height) == PLATFORM_LIMITS["bluesky"].max_edge


def test_a_transparent_png_too_big_at_the_first_edge_goes_as_jpeg_not_a_thumbnail():
    """Audit D2: PNG is tried once at the first edge, then JPEG."""
    noise = Image.effect_noise((1200, 1200), 90).convert("RGBA")
    noise.putalpha(Image.new("L", noise.size, 128))
    out = io.BytesIO()
    noise.save(out, "PNG")
    limits = Limits(900_000, 1200, frozenset({JPEG, PNG}))
    fitted = fit(out.getvalue(), limits)
    assert fitted.mime == JPEG and len(fitted.data) <= limits.max_bytes


def test_a_16_bit_png_is_stored_and_posted_as_8_bit_grey_not_white():
    """Audit D3."""
    out = io.BytesIO()
    Image.new("I;16", (40, 30), 30000).save(out, "PNG")
    stripped = files.strip(out.getvalue())
    with Image.open(io.BytesIO(stripped.data)) as stored:
        assert stored.mode == "L"
        low, high = stored.getextrema()
        assert 100 < low <= high < 140  # 30000 / 65535 of white, not clipped
    fitted = fit(stripped.data, Limits(MB, 20, frozenset({JPEG})))
    with Image.open(io.BytesIO(fitted.data)) as posted:
        assert max(posted.convert("L").getextrema()) < 140


def test_a_missing_image_file_holds_the_draft_instead_of_failing_it(monkeypatch):
    """Audit B4: held by the gate, so no failed attempt halts the platform."""
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    registry.save({"api_platforms": ["mastodon"]})
    idea, media_id = _idea_with_image("A red square.")
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    approve_content(content)
    row = get_content(content)
    assert gate.media_blocker(row) != gate.MISSING_FILE_REASON
    Path(get_media(media_id)["path"]).unlink()
    assert gate.media_blocker(row) == gate.MISSING_FILE_REASON
    assert gate.MISSING_FILE_REASON in _held(content)
    with pytest.raises(preflight.PublishConflict, match="image file is missing"):
        preflight.check_publish_ready(content)


def test_detach_and_swap_list_approved_drafts_with_the_old_image_and_unapprove():
    """Audit A5."""
    idea, old = _idea_with_image("A red square.")
    first = save_content(idea, "mastodon", "With a picture.")["id"]
    approve_content(first)
    draft_view = actions.run("media.drafts", {"idea_id": idea}, origin="agent")
    [row] = draft_view["drafts"]
    assert row["content_id"] == first and row["media_alt"] == "A red square."
    assert row["is_idea_image"] is True

    swapped = _attach(idea, _jpeg(color=(10, 200, 10)))
    assert swapped["old_media_id"] == old
    assert [d["id"] for d in swapped["approved_with_old_image"]] == [first]
    assert "media.unapprove" in swapped["note"]
    row = actions.run("media.drafts", {"idea_id": idea}, origin="agent")["drafts"][0]
    assert row["is_idea_image"] is False

    detached = actions.run("media.detach", {"idea_id": idea}, origin="operator")
    assert detached["approved_with_old_image"] == []  # the swapped image had none
    assert detached["old_media_id"] == swapped["media"]["id"]

    with pytest.raises(ActionError, match="permission"):
        actions.run(
            "media.unapprove",
            {"media_id": old, "content_ids": [first]},
            origin="agent",
        )
    other = store_idea("Other", "Body.", ["mastodon"])
    plain = save_content(other, "mastodon", "Text only.")["id"]
    approve_content(plain)
    result = actions.run(
        "media.unapprove",
        {"media_id": old, "content_ids": [first, plain]},
        origin="operator",
    )
    assert result["unapproved"] == [first] and result["unchanged"] == [plain]
    assert get_content(first)["approved_at"] is None
    assert get_content(plain)["approved_at"] is not None  # not carrying the image
    assert events.recent(1, kinds=["content.unapproved"], idea_id=idea)


def test_ai_alt_drafts_are_for_the_operator_only():
    """Audit C1 / AI POLICY: the model's description never goes to an agent."""
    _, media_id = _idea_with_image()
    for origin in ("agent", "chat"):
        with pytest.raises(ActionError, match="operator only") as refused:
            actions.run("media.draft_alt", {"media_id": media_id}, origin=origin)
        assert refused.value.code == "refused"


def test_the_publish_reads_the_alt_text_again_after_the_claim():
    """Audit A7: alt re-approved after the preflight is the alt posted."""
    from autonomedia.publish import run

    idea, media_id = _idea_with_image("First text.")
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    approve_content(content)
    actions.run(
        "media.set_alt",
        {"media_id": media_id, "alt_text": "Second text."},
        origin="operator",
    )
    approve_content(content)
    image, missing = run._claimed_image(content)
    assert missing is None and image is not None and image.alt == "Second text."
    Path(get_media(media_id)["path"]).unlink()
    image, missing = run._claimed_image(content)
    assert image is None and "missing" in str(missing)


def _claimed_publish(monkeypatch, content: str, publish) -> dict:
    import asyncio

    from autonomedia import apis
    from autonomedia.publish import run

    finished: dict = {}
    monkeypatch.setattr(run, "claim_content_for_publish", lambda *a, **k: 7)
    monkeypatch.setattr(
        run,
        "finish_publish_attempt",
        lambda attempt_id, content_id, status, **kw: finished.update(
            status=status, **kw
        ),
    )
    monkeypatch.setattr(apis, "uses_api", lambda platform: True)
    monkeypatch.setattr(apis, "publish", publish)
    asyncio.run(
        run._claim_and_publish(
            get_content(content), "manual", "/tmp/x", repost=False, retry_review=False
        )
    )
    return finished


def test_only_a_missing_image_file_is_recorded_as_nothing_sent(monkeypatch):
    """Audit A7: a FileNotFoundError from the send itself needs review."""
    from autonomedia.core.status import FAILED, NEEDS_REVIEW

    idea, media_id = _idea_with_image("A red square.")
    content = save_content(idea, "mastodon", "With a picture.")["id"]
    approve_content(content)

    async def send_then_crash(platform, text, key, *, image=None):
        assert image is not None
        raise FileNotFoundError("evidence folder vanished after sending")

    crashed = _claimed_publish(monkeypatch, content, send_then_crash)
    assert crashed["status"] == NEEDS_REVIEW
    assert "nothing was sent" not in crashed["error"]

    sent: list[str] = []

    async def never(platform, text, key, *, image=None):
        sent.append(text)
        return {"status": "published"}

    Path(get_media(media_id)["path"]).unlink()
    gone = _claimed_publish(monkeypatch, content, never)
    assert gone["status"] == FAILED and "nothing was sent" in gone["error"]
    assert sent == []


def test_retention_collects_images_no_idea_or_draft_uses(monkeypatch):
    """Audit B8: unreferenced rows and files go after the grace period."""
    from datetime import UTC, datetime, timedelta

    from autonomedia.core import retention
    from autonomedia.core.database import get_pool

    idea, kept = _idea_with_image()
    drafted_idea = store_idea("Drafted", "Body.", ["mastodon"])
    drafted = _attach(drafted_idea, _jpeg(color=(1, 2, 3)))["media"]["id"]
    save_content(drafted_idea, "mastodon", "Keeps its image.")
    actions.run("media.detach", {"idea_id": drafted_idea}, origin="operator")
    loose_idea = store_idea("Loose", "Body.", ["mastodon"])
    loose = _attach(loose_idea, _jpeg(color=(9, 9, 200)))["media"]["id"]
    actions.run("media.detach", {"idea_id": loose_idea}, origin="operator")
    loose_path = Path(get_media(loose)["path"])
    stray = settings.media_dir / ("0" * 64 + ".jpg")
    stray.write_bytes(b"left by a crash")
    with get_pool() as conn:
        conn.execute("UPDATE media SET created_at = '2000-01-01 00:00:00'")
    later = datetime.now(UTC) + timedelta(days=retention.MEDIA_GRACE_DAYS + 1)

    dry = retention.collect_media(
        later - timedelta(days=retention.MEDIA_GRACE_DAYS), dry_run=True
    )
    assert dry["rows"] == 1 and dry["files"] == 2
    assert get_media(loose) is not None and loose_path.exists()

    result = retention.run(now=later)
    assert result["media_rows_deleted"] == 1 and result["media_files_deleted"] == 2
    assert get_media(loose) is None and not loose_path.exists() and not stray.exists()
    assert get_media(kept) is not None and get_media(drafted) is not None
    assert Path(get_media(drafted)["path"]).exists()
