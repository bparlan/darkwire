"""Contract tests for the per-platform variants listing and re-render.

The variants endpoint is the read side of an append-only store: every spec row
for one idea and platform comes back newest-first by *numeric* spec id, each
row keeps the approval and timestamps it was stored with, and re-rendering
appends an unapproved row while revoking approval from every earlier one.
Ordering by ``created_at`` or by the raw spec string is a visible regression:
``v10`` must outrank ``v2``, and a backdated newer spec must still lead.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia.core import database
from autonomedia.web.main import app

MISSING = "⟨unresolved:"
MASTODON_LIMIT = 500


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "variants.db"))
    # Render the idea verbatim; the gateway is an external boundary and its
    # output would make spec bodies and character counts non-deterministic.
    monkeypatch.setenv("AUTONOMEDIA_LLM", "off")
    database.close_connection()
    database.init_db()
    yield
    database.close_connection()


@pytest.fixture
def client(db) -> TestClient:
    return TestClient(app)


def _idea(body: str = "A plain idea.") -> dict:
    idea_id = database.store_idea("Variants topic", body, ["mastodon"])
    idea = database.get_idea(idea_id)
    assert idea is not None
    return idea


def _rerender(client: TestClient, idea_id: str, platform: str = "mastodon") -> dict:
    response = client.post(f"/api/contents/{idea_id}/{platform}/rerender")
    assert response.status_code == 201
    return response.json()


def _variants(
    client: TestClient, idea_id: str, platform: str = "mastodon"
) -> list[dict]:
    response = client.get(f"/api/contents/{idea_id}/{platform}/variants")
    assert response.status_code == 200
    return response.json()


def _set_created_at(content_id: str, timestamp: str) -> None:
    database.get_pool().execute(
        "UPDATE contents SET created_at = ? WHERE id = ?",
        (timestamp, content_id),
    )
    database.get_pool().commit()


# --- Ordering --------------------------------------------------------------


def test_variants_lists_every_spec_newest_first(client):
    idea = _idea()

    first = _rerender(client, idea["id"])
    second = _rerender(client, idea["id"])
    third = _rerender(client, idea["id"])

    rows = _variants(client, idea["id"])

    assert [row["spec_id"] for row in rows] == ["v3", "v2", "v1"]
    assert [row["id"] for row in rows] == [third["id"], second["id"], first["id"]]
    for row in rows:
        assert {"spec_id", "approved_at", "paused_at", "created_at"} <= row.keys()


def test_variants_order_by_spec_number_not_created_at_or_string_sort(client):
    idea = _idea()
    v1 = database.save_content(idea["id"], "mastodon", "First spec.", spec_id="v1")
    v2 = database.save_content(idea["id"], "mastodon", "Second spec.", spec_id="v2")
    v10 = database.save_content(idea["id"], "mastodon", "Tenth spec.", spec_id="v10")
    # Three orderings that would each put a different row first.
    _set_created_at(v1["id"], "2030-01-01 00:00:00")  # newest timestamp
    _set_created_at(v2["id"], "2020-01-01 00:00:00")  # oldest timestamp
    _set_created_at(v10["id"], "2025-01-01 00:00:00")  # middle timestamp

    rows = _variants(client, idea["id"])

    # Numeric desc: v10, v2, v1. Timestamp desc would be v1, v10, v2;
    # string desc would be v2, v10, v1.
    assert [row["spec_id"] for row in rows] == ["v10", "v2", "v1"]
    assert [row["id"] for row in rows] == [v10["id"], v2["id"], v1["id"]]


# --- Decorated rows --------------------------------------------------------


def test_variants_decorate_each_row_with_chars_limit_and_warnings(client):
    clean_idea = _idea("A plain idea.")
    clean = _rerender(client, clean_idea["id"])

    unresolved_idea = _idea("Try {{brand:acme}} today")
    _rerender(client, unresolved_idea["id"])

    [clean_row] = _variants(client, clean_idea["id"])

    assert clean_row["id"] == clean["id"]
    assert clean_row["body"] == clean["body"]
    assert clean_row["chars"] == len(clean_row["body"])
    assert clean_row["limit"] == MASTODON_LIMIT
    assert clean_row["warnings"] == []

    [marked_row] = _variants(client, unresolved_idea["id"])

    assert f"{MISSING}acme⟩" in marked_row["body"]
    assert marked_row["chars"] == len(marked_row["body"])
    assert marked_row["limit"] == MASTODON_LIMIT
    assert marked_row["warnings"] == [
        {
            "token": f"{MISSING}acme⟩",
            "key": "acme",
            "reason": "unresolved",
        }
    ]


# --- Approval across re-renders -------------------------------------------


def test_rerender_revokes_approval_and_keeps_each_rows_timestamps(client):
    idea = _idea()
    first = _rerender(client, idea["id"])
    second = _rerender(client, idea["id"])
    before = {row["spec_id"]: row for row in _variants(client, idea["id"])}

    approved = client.post(f"/api/contents/{first['id']}/approve")
    assert approved.status_code == 200
    approved_at = approved.json()["approved_at"]
    assert approved_at is not None
    # Reading the list does not disturb the stored approval.
    listed = {row["spec_id"]: row for row in _variants(client, idea["id"])}
    assert listed["v1"]["approved_at"] == approved_at

    third = _rerender(client, idea["id"])

    after = {row["spec_id"]: row for row in _variants(client, idea["id"])}
    assert [row["spec_id"] for row in _variants(client, idea["id"])] == [
        "v3",
        "v2",
        "v1",
    ]
    assert after["v3"]["id"] == third["id"]
    assert after["v3"]["approved_at"] is None
    # Earlier rows lose the approval that belonged to different text, but the
    # rows themselves are immutable: ids, bodies and created_at do not move.
    for spec_id in ("v1", "v2"):
        assert after[spec_id]["id"] == before[spec_id]["id"]
        assert after[spec_id]["body"] == before[spec_id]["body"]
        assert after[spec_id]["created_at"] == before[spec_id]["created_at"]
        assert after[spec_id]["approved_at"] is None
    assert second["id"] == before["v2"]["id"]


# --- Lookup boundaries -----------------------------------------------------


def test_variants_for_an_unknown_platform_is_404(client):
    idea = _idea()

    response = client.get(f"/api/contents/{idea['id']}/myspace/variants")

    assert response.status_code == 404
    assert response.json()["detail"] == "unknown platform: myspace"


def test_variants_for_a_platform_with_no_rows_is_an_empty_list(client):
    idea = _idea()

    response = client.get(f"/api/contents/{idea['id']}/bluesky/variants")

    assert response.status_code == 200
    assert response.json() == []


def test_the_publish_switch_keeps_other_live_variants_approved(db):
    """Audit v2.0 D2: only rows a later row replaced lose their approval."""
    idea_id = database.store_idea("Ref", "Base.", ["mastodon"])
    first = database.save_content(idea_id, "mastodon", "Line one.")["id"]
    second = database.save_content(idea_id, "mastodon", "Line two.", new_line=True)[
        "id"
    ]
    edited = database.save_content(
        idea_id, "mastodon", "Line two, edited.", replaces=second
    )["id"]
    for content_id in (first, second):
        database.approve_content(content_id)

    database.set_platform_publish_state(idea_id, "mastodon", True)

    approved = {
        row["id"]: row["approved_at"] is not None
        for row in database.get_contents(idea_id)
    }
    assert approved == {first: True, second: False, edited: True}
