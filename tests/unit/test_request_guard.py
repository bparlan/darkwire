"""P0.1: only this machine, and only this page, may drive the API.

The server holds signed-in social sessions, so a request is refused when its
Host is not a loopback name (DNS rebinding) or when a state-changing request
comes from another site (cross-site POST from any page the operator opens).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from autonomedia.core.config import settings
from autonomedia.core.database import close_connection, init_db
from autonomedia.web.main import app, bind_address


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    # A guard bug must never write halt flags into the operator's database.
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "guard.db"))
    monkeypatch.delenv("AUTONOMEDIA_ALLOWED_HOSTS", raising=False)
    init_db()
    yield TestClient(app, base_url="http://127.0.0.1:8000")
    close_connection()


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "[::1]:8000"])
def test_loopback_hosts_are_served(client, host):
    assert client.get("/api/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example:8000", "192.168.1.20:8000", ""])
def test_foreign_host_is_refused(client, host):
    response = client.get("/api/health", headers={"host": host})
    assert response.status_code == 400
    assert response.json() == {"detail": "host not allowed"}


def test_extra_hosts_come_from_the_environment(client, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_ALLOWED_HOSTS", "studio.local, mac.lan")
    assert (
        client.get("/api/health", headers={"host": "mac.lan:8000"}).status_code == 200
    )


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "https://evil.example"},
        {"origin": "null"},
        {"origin": "http://localhost:8000"},  # same machine, different origin
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
    ],
)
def test_cross_site_writes_are_refused(client, headers):
    response = client.post("/api/schedule/halt", headers=headers)
    assert response.status_code == 403
    assert response.json() == {"detail": "cross-site request refused"}


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "http://127.0.0.1:8000", "sec-fetch-site": "same-origin"},
        {"sec-fetch-site": "none"},
        {},  # CLI, curl, tests: no browser headers at all
    ],
)
def test_same_origin_and_non_browser_writes_pass_the_guard(client, headers):
    response = client.post(
        "/api/schedule/mode", json={"mode": "bogus"}, headers=headers
    )
    assert response.status_code == 422  # reached the route's own validation


# Some GETs launch signed-in Chromium (connection probes), so a cross-site
# <img>/fetch must not reach any route. /api/health is used here because it
# has no side effects even if the guard regressed.
@pytest.mark.parametrize(
    "headers",
    [
        {"sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors"},  # <img>
        {"sec-fetch-site": "same-site", "sec-fetch-mode": "cors"},
        {"origin": "https://evil.example"},  # browser without Fetch Metadata
        # A cross-site link may open the page, never an API route.
        {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"},
    ],
)
def test_cross_site_reads_are_refused(client, headers):
    response = client.get("/api/health", headers=headers)
    assert response.status_code == 403
    assert response.json() == {"detail": "cross-site request refused"}


@pytest.mark.parametrize(
    "headers",
    [
        {"sec-fetch-site": "same-origin", "sec-fetch-mode": "cors"},
        {"sec-fetch-site": "none", "sec-fetch-mode": "navigate"},  # typed URL
        {},
    ],
)
def test_same_origin_and_non_browser_reads_pass(client, headers):
    assert client.get("/api/health", headers=headers).status_code == 200


def test_a_cross_site_link_may_open_the_dashboard(client):
    headers = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}
    assert client.get("/", headers=headers).status_code == 200


@pytest.mark.parametrize("dest", ["iframe", "frame", "embed", "object"])
def test_another_site_cannot_frame_the_dashboard(client, dest):
    headers = {
        "sec-fetch-site": "cross-site",
        "sec-fetch-mode": "navigate",
        "sec-fetch-dest": dest,
    }
    assert client.get("/", headers=headers).status_code == 403


@pytest.mark.parametrize("path", ["/", "/static/app.js"])
def test_the_dashboard_refuses_to_be_framed(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["content-security-policy"] == "frame-ancestors 'none'"


def test_a_cross_site_navigation_cannot_post(client):
    headers = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}
    assert client.post("/api/schedule/halt", headers=headers).status_code == 403


def test_server_binds_loopback_by_default(monkeypatch):
    monkeypatch.delenv("AUTONOMEDIA_HOST", raising=False)
    monkeypatch.delenv("AUTONOMEDIA_PORT", raising=False)
    monkeypatch.delenv("AUTONOMEDIA_ALLOWED_HOSTS", raising=False)
    assert bind_address() == ("127.0.0.1", 8000)
    assert settings.allowed_hosts == {"127.0.0.1", "localhost", "::1"}


def test_bind_address_is_configurable(monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_HOST", "0.0.0.0")
    monkeypatch.setenv("AUTONOMEDIA_PORT", "8123")
    assert bind_address() == ("0.0.0.0", 8123)
