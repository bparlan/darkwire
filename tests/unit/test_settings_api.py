"""P0.2: /api/settings exposes the registry; the Settings page is built from it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia.core.config import PLATFORMS, registry
from autonomedia.core.database import init_db
from autonomedia.web.main import app


@pytest.fixture
def client(monkeypatch) -> TestClient:
    for spec in registry.REGISTRY:
        if spec.env:
            monkeypatch.delenv(spec.env, raising=False)
    init_db()
    return TestClient(app)


def _by_key(payload: dict) -> dict[str, dict]:
    return {row["key"]: row for row in payload["settings"]}


def test_get_lists_every_registry_setting_with_its_source(client):
    payload = client.get("/api/settings").json()
    rows = _by_key(payload)

    assert list(rows) == [spec.key for spec in registry.REGISTRY]
    assert payload["safe_mode"] is False
    assert payload["groups"] == list(registry.GROUPS)
    timezone = rows["timezone"]
    assert timezone["value"] == "UTC"
    assert (timezone["source"], timezone["locked"]) == ("default", False)
    assert rows["sched_platform_caps"]["options"] == list(PLATFORMS)
    assert rows["scheduler_mode"]["choices"] == ["off", "dry", "live"]
    assert rows["publishable_platforms"]["value"] == ["mastodon"]  # JSON-safe


def test_put_saves_and_reports_the_new_source(client):
    response = client.put(
        "/api/settings",
        json={"values": {"timezone": "Europe/Istanbul", "sched_min_gap_minutes": 60}},
    )

    assert response.status_code == 200
    rows = _by_key(response.json())
    assert (rows["timezone"]["value"], rows["timezone"]["source"]) == (
        "Europe/Istanbul",
        "db",
    )
    assert rows["sched_min_gap_minutes"]["value"] == 60.0


def test_put_refuses_invalid_values_and_saves_nothing(client):
    response = client.put(
        "/api/settings",
        json={"values": {"timezone": "UTC+2", "sched_min_gap_minutes": 60}},
    )

    assert response.status_code == 422
    errors = response.json()["detail"]["errors"]
    assert set(errors) == {"timezone"}
    assert (
        _by_key(client.get("/api/settings").json())["sched_min_gap_minutes"]["source"]
        == "default"
    )


def test_delete_resets_to_the_fallback(client):
    client.put("/api/settings", json={"values": {"sched_soft_pool": 4}})

    response = client.delete("/api/settings/sched_soft_pool")

    assert response.status_code == 200
    row = _by_key(response.json())["sched_soft_pool"]
    assert (row["value"], row["source"]) == (10, "default")


def test_delete_unknown_setting_is_404(client):
    assert client.delete("/api/settings/no_such_setting").status_code == 404


def test_safe_mode_is_reported_and_locks_publishing(client, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_SAFE_MODE", "1")

    payload = client.get("/api/settings").json()
    row = _by_key(payload)["publish_enabled"]
    assert payload["safe_mode"] is True
    assert (row["value"], row["source"], row["locked"]) == (False, "safe_mode", True)

    response = client.put("/api/settings", json={"values": {"publish_enabled": True}})
    assert response.status_code == 422


def test_scheduler_mode_endpoint_writes_the_same_setting(client):
    client.post("/api/schedule/mode", json={"mode": "dry"})

    row = _by_key(client.get("/api/settings").json())["scheduler_mode"]
    assert (row["value"], row["source"]) == ("dry", "db")


# --- where Setup shows a setting (M40S3) -------------------------------------------
def test_every_setting_has_one_place_and_few_are_everyday(client):
    rows = client.get("/api/settings").json()["settings"]
    by_place: dict[str, set[str]] = {"everyday": set(), "platforms": set()}
    for row in rows:
        by_place.setdefault(row["place"], set()).add(row["key"])
    assert set(by_place) == {"everyday", "platforms", "advanced"}
    assert len(by_place["everyday"]) <= 13  # the theme was the 13th (M50S5)
    assert by_place["platforms"] == {
        "publishable_platforms",
        "api_platforms",
        "sched_platform_caps",
        "rewrite_hints",
    }


def _card(client, platform: str) -> dict:
    rows = client.get("/api/connections").json()
    return next(row for row in rows if row["platform"] == platform)["settings"]


def test_a_card_changes_only_its_own_platform(client):
    client.put(
        "/api/settings",
        json={"values": {"rewrite_hints": {"x": "Short."}, "api_platforms": ["x"]}},
    )
    before = _by_key(client.get("/api/settings").json())["sched_platform_caps"]["value"]

    def change(platform: str, **body):
        return client.put(f"/api/connections/{platform}/settings", json=body)

    assert change("mastodon", daily_limit=2).status_code == 200
    assert change("mastodon", through="api", notes=" Plain  words. ").json()[
        "settings"
    ] == {
        "daily_limit": 2,
        "through": "api",
        "api_name": "official API",
        "notes": "Plain words.",
    }
    rows = _by_key(client.get("/api/settings").json())
    assert rows["sched_platform_caps"]["value"] == {**before, "mastodon": 2}
    assert rows["api_platforms"]["value"] == ["mastodon", "x"]
    assert rows["rewrite_hints"]["value"] == {"mastodon": "Plain words.", "x": "Short."}

    assert change("mastodon", through="browser", notes="").status_code == 200
    rows = _by_key(client.get("/api/settings").json())
    assert rows["api_platforms"]["value"] == ["x"]
    assert rows["rewrite_hints"]["value"] == {"x": "Short."}
    assert _card(client, "x")["api_name"] == "Buffer"


def test_a_refused_card_change_saves_nothing(client):
    before = _card(client, "nostr")
    assert before["api_name"] is None  # one way to post, no choice shown
    for body in (
        {"daily_limit": 101, "notes": "New."},
        {"daily_limit": -1},
        {"through": "browser", "daily_limit": 1},
        {"notes": "x" * 301},
        {"through": "pigeon"},
    ):
        answer = client.put("/api/connections/nostr/settings", json=body)
        assert answer.status_code == 422, body
    assert _card(client, "nostr") == before
    assert client.put("/api/connections/nope/settings", json={}).status_code in (
        404,
        422,
    )


def test_two_cards_saved_together_both_keep_their_change(client):
    from concurrent.futures import ThreadPoolExecutor

    names = list(registry.DEFAULT_PLATFORM_CAPS)
    with ThreadPoolExecutor(len(names)) as pool:
        list(pool.map(lambda n: registry.set_platform(n, daily_limit=9), names))
    assert set(registry.get("sched_platform_caps").values()) == {9}
