"""Contract tests for deterministic drafts, contents uniqueness, fingerprints.

Pins the M18S2 requirements that make local state predictable: drafts render
byte-identically with no RNG, clock or socket (R-18S2-08); the ``contents``
table stores one draft per idea/platform/spec and edits only append
(R-18S2-07); and the browser fingerprint is chosen once per host and reused
from ``session.json`` (R-18S2-06).
"""

from __future__ import annotations

import json
import random
import socket
import sqlite3
import sys
import time

import pytest

from autonomedia.browser.provider import BrowserProvider
from autonomedia.browser.session import SESSION_FILENAME, fingerprint
from autonomedia.content.render import draft_limit, render_draft, render_idea_draft
from autonomedia.core import database
from autonomedia.core.config import PLATFORMS as CAPABILITY_PLATFORMS
from autonomedia.core.platform import HANDLERS, _ensure_handlers_registered
from autonomedia.publish.permalinks import PERMALINKS
from autonomedia.publish.preflight import PUBLISHABLE_PLATFORMS

PLATFORMS = ("mastodon", "linkedin", "x", "bluesky", "threads", "facebook_pages")
LINK = "https://example.com/draft"
LONG_CONTENT = "Lead line for the draft\n" + "Detailed body sentence. " * 8
OVERSIZE_CONTENT = "Lead line for the draft\n" + "Detailed body sentence. " * 40


@pytest.fixture
def contents_db(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "drafts.db"))
    database.close_connection()
    database.init_db()
    yield
    database.close_connection()


def _session_profile(tmp_path, user_agent: str, viewport: dict[str, int]):
    profile = tmp_path / "profiles" / "mastodon"
    profile.mkdir(parents=True)
    (profile / SESSION_FILENAME).write_text(
        json.dumps(
            {
                "handle": "operator",
                "verified_at": "2026-12-12T12:00:00+00:00",
                "user_agent": user_agent,
                "viewport": viewport,
            }
        ),
        encoding="utf-8",
    )
    return profile


# --- R-18S2-08: deterministic drafts ----------------------------------------


@pytest.mark.parametrize("platform", PLATFORMS)
def test_draft_is_byte_identical_across_runs(platform):
    first = render_draft(platform, LONG_CONTENT, hashtags=["Alpha"], link=LINK)
    second = render_draft(platform, LONG_CONTENT, hashtags=["Alpha"], link=LINK)

    assert first.encode("utf-8") == second.encode("utf-8")


@pytest.mark.parametrize("platform", PLATFORMS)
def test_render_is_stable_with_and_without_the_tag_and_link_envelope(platform):
    bare = [render_draft(platform, "Short draft line.") for _ in range(2)]
    envelope = {"hashtags": ["Alpha", "Beta"], "link": LINK}
    enveloped = [
        render_draft(platform, "Short draft line.", **envelope) for _ in range(2)
    ]

    assert bare[0] == bare[1]
    assert enveloped[0] == enveloped[1]
    assert LINK not in bare[0]
    assert "Alpha" in enveloped[0]


@pytest.mark.parametrize("platform", PLATFORMS)
def test_render_keeps_the_article_link(platform):
    body = render_draft(platform, "Short draft line.", link=LINK)

    assert LINK in body


def test_a_long_mastodon_text_keeps_its_words_whole():
    words = "newsletter " * 30  # a word crosses every fixed cut
    assert render_draft("mastodon", words) == words.strip()


def test_x_truncates_and_mastodon_rejects_an_oversize_body():
    tweet = render_draft("x", OVERSIZE_CONTENT)

    assert len(tweet) <= 280
    assert tweet.endswith("...")
    with pytest.raises(ValueError, match="mastodon draft"):
        render_draft("mastodon", OVERSIZE_CONTENT)


@pytest.mark.parametrize("platform", ("x", "bluesky", "threads", "facebook_pages"))
def test_truncation_keeps_the_disclosure_tag_and_link(platform):
    huge = "Detailed body sentence. " * 5000
    body = render_draft(platform, huge, hashtags=["Launch"], link=LINK, disclose=True)

    assert len(body) <= draft_limit(platform)
    assert "#ad" in body
    assert LINK in body


def test_every_available_and_publishable_handler_has_the_composer_contract():
    _ensure_handlers_registered()

    assert set(CAPABILITY_PLATFORMS) == set(HANDLERS)
    assert set(PUBLISHABLE_PLATFORMS) <= set(HANDLERS)
    from autonomedia.apis import API_ONLY

    for platform in PUBLISHABLE_PLATFORMS:
        handler = HANDLERS[platform]
        if platform in API_ONLY:
            # No browser path: compose refuses and the API proves the post.
            assert not hasattr(handler, "find_composer")
            continue
        assert hasattr(handler, "find_composer")
        assert hasattr(handler, "COMPOSER_PLACEHOLDERS")
        assert hasattr(handler, "CLASSIC_COMPOSER_SELECTOR")
        assert platform in PERMALINKS


@pytest.mark.parametrize(
    ("idea_type", "disclosed"),
    [("RefLink", True), ("SelfPromotion", False), ("idea", False)],
)
@pytest.mark.parametrize("platform", PLATFORMS)
def test_referral_posts_carry_the_ad_label_and_own_work_does_not(
    platform, idea_type, disclosed
):
    body = render_idea_draft(platform, "Text.", {"type": idea_type, "link_url": LINK})

    assert ("#ad" in body.split()) is disclosed


def test_disclosure_is_first_tag_and_duplicates_are_not_appended():
    body = render_draft(
        "mastodon",
        "A launch note with #launch already in the body. " * 3,
        hashtags=["#Launch", "Alpha", "#ad"],
        disclose=True,
    )

    assert body.count("#launch") == 3
    assert body.count("#ad") == 1
    assert body.count("#Alpha") == 1


@pytest.mark.parametrize(
    "platform",
    ("mastodon", "linkedin", "x", "bluesky", "threads", "facebook_pages"),
)
def test_every_platform_renders_a_fitting_post(platform):
    body = render_draft(
        platform,
        "A short launch note.",
        hashtags=["Launch"],
        mentions=["@operator"],
        link=LINK,
        disclose=True,
    )

    assert body.strip()
    assert len(body) <= draft_limit(platform)
    assert "@operator" in body
    assert LINK in body
    assert "#ad" in body


@pytest.mark.parametrize("platform", PLATFORMS)
def test_render_uses_no_rng_and_no_clock(monkeypatch, platform):
    def _forbidden(*_args, **_kwargs):
        raise AssertionError("draft rendering must not use randomness or the clock")

    for name in ("random", "choice", "uniform", "randint"):
        monkeypatch.setattr(random, name, _forbidden)
    monkeypatch.setattr(time, "time", _forbidden)

    body = render_draft(platform, "Deterministic draft.", hashtags=["Alpha"], link=LINK)

    assert "Alpha" in body


@pytest.mark.parametrize("platform", PLATFORMS)
def test_render_opens_no_socket(monkeypatch, platform):
    def _forbidden(*_args, **_kwargs):
        raise AssertionError("draft rendering must not touch the network")

    monkeypatch.setattr(socket, "socket", _forbidden)
    monkeypatch.setattr(socket, "create_connection", _forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", _forbidden)

    body = render_draft(platform, "Offline draft.", hashtags=["Alpha"], link=LINK)

    assert "Alpha" in body


# --- R-18S2-07: contents uniqueness ----------------------------------------


def test_contents_unique_per_platform(contents_db):
    idea_id = "idea-unique"

    database.save_content(idea_id, "mastodon", "First draft.")

    with pytest.raises(sqlite3.IntegrityError):
        database.save_content(idea_id, "mastodon", "Rewrite.", spec_id="v1")

    stored = database.get_contents(idea_id)
    assert [row["body"] for row in stored] == ["First draft."]


def test_repeated_edits_append_advancing_spec_ids(contents_db):
    idea_id = "idea-edits"

    written = [
        database.save_content(idea_id, "linkedin", f"Draft {number}.")
        for number in range(4)
    ]

    assert [row["spec_id"] for row in written] == ["v1", "v2", "v3", "v4"]
    stored = database.get_contents(idea_id)
    assert [row["spec_id"] for row in stored] == ["v1", "v2", "v3", "v4"]
    assert [row["body"] for row in stored] == [
        f"Draft {number}." for number in range(4)
    ]


# --- R-18S2-06: fingerprint stability --------------------------------------


def test_fingerprint_stable_across_launches():
    first = fingerprint()
    second = fingerprint()

    assert first == second
    assert first["user_agent"] == second["user_agent"]

    first["viewport"]["width"] = 1
    assert fingerprint()["viewport"] == second["viewport"]


@pytest.mark.parametrize(
    ("host", "token"),
    [("darwin", "Macintosh"), ("linux", "Linux"), ("win32", "Windows")],
)
def test_fingerprint_ua_matches_chromium_and_host_os(monkeypatch, host, token):
    monkeypatch.setattr(sys, "platform", host)

    user_agent = fingerprint()["user_agent"]

    assert "Chrome/" in user_agent
    assert token in user_agent


def test_provider_presents_the_host_fingerprint_not_a_stored_one(tmp_path):
    """P2.3 (F11) replaced R-18S2-06's per-profile reuse.

    A fingerprint stored at connect time froze that day's Chrome version while
    the engine moved on; the client hints always report the real engine, so
    every launch now presents the host's current fingerprint.
    """
    session_ua = "Mozilla/5.0 Session Fingerprint"
    session_viewport = {"width": 1280, "height": 800}
    profile = _session_profile(tmp_path, session_ua, session_viewport)

    descriptor = BrowserProvider(str(profile))._descriptor()

    assert descriptor == fingerprint()


def test_explicit_provider_fingerprint_beats_the_session(tmp_path):
    profile = _session_profile(
        tmp_path, "Mozilla/5.0 Session Fingerprint", {"width": 1280, "height": 800}
    )
    explicit = {
        "user_agent": "Mozilla/5.0 Explicit",
        "viewport": {"width": 900, "height": 600},
    }

    descriptor = BrowserProvider(
        str(profile),
        user_agent=explicit["user_agent"],
        viewport=explicit["viewport"],
    )._descriptor()

    assert descriptor == explicit
