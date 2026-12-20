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
from autonomedia.actions import ActionError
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
        "media.attach", {"idea_id": idea, "path": str(picture)}, origin="agent"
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
    text = tmp_path / "notes.txt"
    text.write_text("hello")
    with pytest.raises(ActionError, match="not a readable image"):
        actions.run(
            "media.attach", {"idea_id": idea, "path": str(text)}, origin="operator"
        )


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
    assert saved["media"]["alt_origin"] == "ai"
    agent = actions.run(
        "media.set_alt", {"media_id": media_id, "alt_text": "A cat."}, origin="agent"
    )
    assert agent["media"]["alt_origin"] == "agent"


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
    held = {"platform": "mastodon", "media_id": "m", "media_alt": ""}
    assert gate.media_blocker(held) == gate.NO_ALT_REASON
    assert (
        gate.media_blocker({**held, "platform": "lens", "media_alt": "A dog."}) is None
    )
    from autonomedia.core.config.platforms import PLATFORM_META

    assert set(PLATFORM_META) == gate.IMAGE_PLATFORMS  # every platform since M34S2


def test_hosted_platforms_need_a_blossom_host_and_a_nostr_key(monkeypatch):
    from autonomedia.apis import nostr

    held = {"platform": "farcaster", "media_id": "m", "media_alt": "A dog."}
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
