"""Contract tests for /api/brands: one handle per platform, case-insensitive keys.

A brand key is the stable identity an idea body names in ``{{brand:key}}``, so
every write path must resolve it without regard to case, a duplicate must not
silently create a second row, and coverage must name exactly the connectable
platforms a brand has no handle for.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia.content.brands import resolve_brands
from autonomedia.core import database
from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.web.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "brands.db"))
    database.close_connection()
    database.init_db()
    yield TestClient(app)
    database.close_connection()


def _create(client: TestClient, key: str, **extra):
    return client.post("/api/brands", json={"key": key, **extra})


def _put_handle(
    client: TestClient,
    key: str,
    platform: str,
    username: str,
    profile_url: str | None = None,
):
    payload: dict[str, str] = {"username": username}
    if profile_url is not None:
        payload["profile_url"] = profile_url
    return client.put(f"/api/brands/{key}/handles/{platform}", json=payload)


def _coverage(client: TestClient) -> dict[str, list[str]]:
    rows = client.get("/api/brands/coverage").json()
    return {row["key"]: row["missing"] for row in rows}


# --- Create ----------------------------------------------------------------


def test_create_brand_returns_empty_handles_and_is_stale(client):
    response = _create(client, "OpenAI", display_name="OpenAI Inc")

    assert response.status_code == 201
    brand = response.json()
    assert brand["key"] == "OpenAI"
    assert brand["display_name"] == "OpenAI Inc"
    assert brand["handles"] == {}
    assert brand["archived_at"] is None
    assert brand["checked_at"] is None
    assert brand["stale"] is True


def test_duplicate_key_is_a_case_insensitive_conflict(client):
    assert _create(client, "OpenAI").status_code == 201

    response = _create(client, "openai")

    assert response.status_code == 409
    assert response.json()["detail"] == "brand already exists: openai"
    assert [brand["key"] for brand in client.get("/api/brands").json()] == ["OpenAI"]


def test_opening_a_legacy_database_backfills_baseline_hashtags(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE brands ("
            "key TEXT PRIMARY KEY COLLATE NOCASE, "
            "display_name TEXT NOT NULL, "
            "checked_at TIMESTAMP, "
            "archived_at TIMESTAMP"
            ")"
        )
        connection.execute(
            "INSERT INTO brands (key, display_name) VALUES ('kalshi', 'Kalshi HQ')"
        )

    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(path))
    database.close_connection()
    database.init_db()
    try:
        assert database.get_brand("kalshi")["hashtag"] == "#KalshiHQ"
    finally:
        database.close_connection()


# --- Rename ----------------------------------------------------------------


def test_rename_updates_the_display_name_and_keeps_key_and_handles(client):
    _create(client, "OpenAI")
    _put_handle(client, "openai", "mastodon", "@OpenAI")

    response = client.patch("/api/brands/openai", json={"display_name": "OpenAI Inc"})

    assert response.status_code == 200
    brand = response.json()
    assert brand["key"] == "OpenAI"
    assert brand["display_name"] == "OpenAI Inc"
    assert brand["handles"]["mastodon"]["username"] == "@OpenAI"
    assert client.get("/api/brands").json()[0]["display_name"] == "OpenAI Inc"


def test_create_derives_the_baseline_hashtag_from_the_display_name(client):
    response = _create(client, "Kalshi", display_name="Kalshi HQ")

    assert response.status_code == 201
    assert response.json()["hashtag"] == "#KalshiHQ"


def test_create_stores_a_normalized_explicit_hashtag(client):
    response = _create(client, "kalshi", hashtag="Kalshi_HQ")

    assert response.status_code == 201
    assert response.json()["hashtag"] == "#Kalshi_HQ"


def test_patch_hashtag_keeps_the_key_and_display_name(client):
    _create(client, "Kalshi", display_name="Kalshi HQ")

    response = client.patch("/api/brands/kalshi", json={"hashtag": "#PredictionMarket"})

    assert response.status_code == 200
    brand = response.json()
    assert brand["key"] == "Kalshi"
    assert brand["display_name"] == "Kalshi HQ"
    assert brand["hashtag"] == "#PredictionMarket"


def test_clearing_the_hashtag_derives_it_from_the_display_name(client):
    _create(client, "Kalshi", display_name="Kalshi HQ", hashtag="#Old")
    client.patch("/api/brands/kalshi", json={"display_name": "Kalshi Inc"})

    response = client.patch("/api/brands/kalshi", json={"hashtag": ""})

    assert response.status_code == 200
    assert response.json()["hashtag"] == "#KalshiInc"


def test_rename_keeps_an_explicit_hashtag(client):
    _create(client, "Kalshi", display_name="Kalshi HQ", hashtag="#Old")

    response = client.patch("/api/brands/kalshi", json={"display_name": "Kalshi Inc"})

    assert response.status_code == 200
    assert response.json()["hashtag"] == "#Old"


def test_patch_without_fields_is_rejected(client):
    _create(client, "kalshi")

    response = client.patch("/api/brands/kalshi", json={})

    assert response.status_code == 422


def test_rename_for_an_unknown_brand_is_not_found(client):
    response = client.patch("/api/brands/ghost", json={"display_name": "Ghost"})

    assert response.status_code == 404
    assert response.json()["detail"] == "unknown brand: ghost"


# --- Handles ---------------------------------------------------------------


def test_handle_write_resolves_the_key_case_insensitively(client):
    _create(client, "OpenAI")

    response = _put_handle(client, "openai", "mastodon", "@OpenAI")

    assert response.status_code == 200
    brand = response.json()
    assert brand["key"] == "OpenAI"
    assert brand["handles"]["mastodon"] == {
        "username": "@OpenAI",
        "profile_url": None,
    }
    listed = client.get("/api/brands").json()
    assert [brand["handles"] for brand in listed] == [
        {"mastodon": {"username": "@OpenAI", "profile_url": None}}
    ]


def test_handle_put_replaces_the_previous_username_for_that_platform(client):
    _create(client, "openai")

    first = _put_handle(client, "openai", "mastodon", "@old", "https://old.example")
    second = _put_handle(client, "openai", "mastodon", "@new", "https://new.example")

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["handles"] == {
        "mastodon": {"username": "@new", "profile_url": "https://new.example"}
    }
    assert len(client.get("/api/brands").json()[0]["handles"]) == 1


def test_handle_put_without_profile_url_keeps_the_stored_link(client):
    """The handle editor sends usernames only; it must not erase the stored URL."""
    _create(client, "openai")
    _put_handle(
        client,
        "openai",
        "linkedin",
        "openai",
        "https://www.linkedin.com/company/openai",
    )

    response = _put_handle(client, "openai", "linkedin", "OpenAI")

    assert response.status_code == 200
    assert response.json()["handles"]["linkedin"] == {
        "username": "OpenAI",
        "profile_url": "https://www.linkedin.com/company/openai",
    }


@pytest.mark.parametrize(
    ("platform", "url", "expected"),
    [
        ("linkedin", "https://www.linkedin.com/in/bparlan/", "bparlan"),
        ("facebook_pages", "https://www.facebook.com/parlanart", "parlanart"),
        (
            "mastodon",
            "https://mastodon.social/@siyah",
            "@siyah@mastodon.social",
        ),
        ("x", "https://x.com/OpenAI", "@OpenAI"),
        ("threads", "https://www.threads.net/@bparlan", "@bparlan"),
        (
            "bluesky",
            "https://bsky.app/profile/bparlan.bsky.social",
            "bparlan.bsky.social",
        ),
    ],
)
def test_handle_put_normalizes_a_profile_url_before_storage(
    client, platform, url, expected
):
    _create(client, "openai")

    response = _put_handle(client, "openai", platform, url)

    assert response.status_code == 200
    assert response.json()["handles"][platform] == {
        "username": expected,
        "profile_url": url,
    }


def test_legacy_url_handle_resolves_to_a_mention(client):
    _create(client, "openai")
    conn = database.get_pool()
    for platform, url in (
        ("linkedin", "https://www.linkedin.com/in/bparlan/"),
        ("mastodon", "https://mastodon.social/@siyah"),
        ("x", "https://x.com/OpenAI"),
    ):
        conn.execute(
            "INSERT INTO brand_handles (brand_key, platform, username, profile_url) "
            "VALUES (?, ?, ?, ?)",
            ("openai", platform, url, None),
        )
    conn.commit()

    assert resolve_brands("{{brand:openai}}", "linkedin")[0] == "bparlan"
    assert resolve_brands("{{brand:openai}}", "mastodon")[0] == "@siyah@mastodon.social"
    assert resolve_brands("{{brand:openai}}", "x")[0] == "@OpenAI"


@pytest.mark.parametrize(
    ("platform", "payload", "detail"),
    [
        ("myspace", {"username": "@OpenAI"}, "platform is not connectable: myspace"),
        ("mastodon", {"username": "   "}, "username must not be empty"),
        ("mastodon", {"username": ""}, None),
    ],
)
def test_invalid_handle_writes_are_rejected(client, platform, payload, detail):
    _create(client, "openai")

    response = client.put(f"/api/brands/openai/handles/{platform}", json=payload)

    assert response.status_code == 422
    if detail is not None:
        assert response.json()["detail"] == detail
    assert client.get("/api/brands").json()[0]["handles"] == {}


def test_handle_write_for_an_unknown_brand_is_not_found(client):
    response = _put_handle(client, "ghost", "mastodon", "@ghost")

    assert response.status_code == 404
    assert response.json()["detail"] == "unknown brand: ghost"


# --- Coverage --------------------------------------------------------------


def test_coverage_names_exactly_the_missing_connectable_platforms(client):
    _create(client, "openai")
    assert _coverage(client) == {"openai": list(CONNECTABLE_PLATFORMS)}

    _put_handle(client, "openai", "mastodon", "@OpenAI")

    assert _coverage(client) == {
        "openai": [
            platform for platform in CONNECTABLE_PLATFORMS if platform != "mastodon"
        ]
    }

    for platform in CONNECTABLE_PLATFORMS:
        _put_handle(client, "openai", platform, "@OpenAI")

    assert _coverage(client) == {"openai": []}


# --- Staleness -------------------------------------------------------------


def test_recheck_records_a_check_and_clears_staleness(client):
    assert _create(client, "openai").json()["stale"] is True

    checked = client.post("/api/brands/openai/recheck")

    assert checked.status_code == 200
    assert checked.json()["checked_at"] is not None
    assert checked.json()["stale"] is False


def _set_checked_at(key: str, value: str) -> None:
    database.get_pool().execute(
        "UPDATE brands SET checked_at = ? WHERE key = ?", (value, key)
    )
    database.get_pool().commit()


def test_staleness_boundary_is_strictly_older_than_the_window(client, monkeypatch):
    monkeypatch.setenv("BRAND_STALE_DAYS", "10")
    _create(client, "openai")
    fixed = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

    # Staleness is computed in the brands table module.
    monkeypatch.setattr(database.brands, "datetime", FrozenDateTime)

    _set_checked_at("openai", (fixed - timedelta(days=10)).isoformat())
    assert database.get_brand("openai")["stale"] is False

    _set_checked_at("openai", (fixed - timedelta(days=10, seconds=1)).isoformat())
    assert database.get_brand("openai")["stale"] is True


# --- Archive lifecycle -----------------------------------------------------


def test_archive_hides_a_brand_from_list_and_coverage_until_restored(client):
    _create(client, "openai")
    _put_handle(client, "openai", "mastodon", "@OpenAI")

    archived = client.post("/api/brands/openai/archive")

    assert archived.status_code == 200
    assert archived.json()["archived_at"] is not None
    assert client.get("/api/brands").json() == []
    assert _coverage(client) == {}
    archived_rows = client.get(
        "/api/brands", params={"include_archived": "true"}
    ).json()
    assert [(row["key"], row["archived_at"] is not None) for row in archived_rows] == [
        ("openai", True)
    ]

    restored = client.post("/api/brands/openai/unarchive")

    assert restored.status_code == 200
    assert restored.json()["archived_at"] is None
    assert [row["key"] for row in client.get("/api/brands").json()] == ["openai"]
    assert _coverage(client) == {
        "openai": [
            platform for platform in CONNECTABLE_PLATFORMS if platform != "mastodon"
        ]
    }


@pytest.mark.parametrize("action", ["recheck", "archive", "unarchive"])
def test_lifecycle_action_for_an_unknown_brand_is_not_found(client, action):
    response = client.post(f"/api/brands/ghost/{action}")

    assert response.status_code == 404
    assert response.json()["detail"] == "unknown brand: ghost"


# --- Tokens and resolution -------------------------------------------------


def test_token_list_offers_only_active_brands(client):
    _create(client, "openai")
    _create(client, "retired")
    client.post("/api/brands/retired/archive")

    assert client.get("/api/brands/tokens").json() == ["{{brand:openai}}"]


def test_archived_brand_still_resolves_inside_a_draft_body(client):
    _create(client, "openai")
    _put_handle(client, "openai", "mastodon", "@OpenAI")
    client.post("/api/brands/openai/archive")

    body, warnings = resolve_brands("Try {{brand:openai}} today", "mastodon")

    assert body == "Try @OpenAI today"
    assert warnings == []
