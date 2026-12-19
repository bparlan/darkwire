"""Contract tests for /api/health: fixed rail payload, degrade never 500.

The dashboard rail reads ``{version, increment, db, runtime, tests, src}``.
A probe that raises must mark every section ``unknown`` and still answer 200,
so the rail renders a degraded state instead of losing the whole page.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from autonomedia import __version__
from autonomedia.core.status import FAILED, MISSING, OK, UNKNOWN
from autonomedia.web.main import app
from autonomedia.web.routers import health as health_router

SECTIONS = ("db", "runtime", "tests", "src")


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_health_payload_has_the_rail_shape(client):
    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"version", "increment", *SECTIONS}
    assert payload["version"] == __version__
    assert payload["increment"] == UNKNOWN or re.fullmatch(
        r"INC-\d{2,}", payload["increment"]
    )
    for section in SECTIONS:
        assert payload[section] in {OK, MISSING, UNKNOWN, FAILED}


def test_failing_probe_degrades_every_section_and_never_500s(client, monkeypatch):
    async def _boom():
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(health_router, "get_health_status", _boom)

    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"version", "increment", *SECTIONS}
    assert payload["version"] == __version__
    assert payload["increment"] == UNKNOWN
    assert {payload[section] for section in SECTIONS} == {UNKNOWN}


def test_probe_values_merge_over_the_unknown_defaults(client, monkeypatch):
    async def _partial():
        return {"db": OK, "increment": "INC-19"}

    monkeypatch.setattr(health_router, "get_health_status", _partial)

    payload = client.get("/api/health").json()

    assert payload["db"] == OK
    assert payload["increment"] == "INC-19"
    assert {payload[section] for section in ("runtime", "tests", "src")} == {UNKNOWN}
