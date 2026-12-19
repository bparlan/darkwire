"""Contract tests for the read-only connection health probes.

A local cookie proves a login happened once; the probes ask the platform over
that profile's own cookies and report what the platform answered. These tests
pin the verdicts (live / needs refresh / unknown), the endpoints read, and the
promise that a platform without a session never launches a browser.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from autonomedia.browser import health
from autonomedia.browser.session import write_session
from autonomedia.cli import main as cli_main
from autonomedia.cli.commands import platforms as cli_platforms
from autonomedia.core import database
from autonomedia.web.main import app
from autonomedia.web.routers import connections as connections_router


class _Response:
    def __init__(self, status: int, location: str | None = None):
        self.status = status
        self.headers = {"location": location} if location else {}


class _Request:
    def __init__(self, response):
        self.response = response
        self.urls: list[str] = []

    async def get(self, url: str, **kwargs):
        self.urls.append(url)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class _Page:
    def __init__(self, shell: bool | str | None = None):
        self.shell = shell
        self.visited: str | None = None

    async def goto(self, url: str, **kwargs):
        self.visited = url
        return None

    async def evaluate(self, script: str, key: str | None = None):
        return self.shell


class _Context:
    def __init__(self, response=None, shell=None):
        self.request = _Request(response if response is not None else _Response(200))
        self.page = _Page(shell)

    async def pages(self):
        return [self.page]

    async def new_page(self):
        return self.page

    async def cookies(self):
        return []


class _Launch:
    """A provider factory that hands out one prepared context and records itself."""

    def __init__(self, context: _Context):
        self.context = context
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, data_dir: str, **kwargs):
        self.calls.append((data_dir, kwargs))
        return self

    async def __aenter__(self):
        return self.context

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "connections.db"))
    database.close_connection()
    database.init_db()
    yield TestClient(app)
    database.close_connection()


def _profile(tmp_path, platform: str):
    path = tmp_path / "profiles" / platform
    write_session(path, "operator")
    return path


def test_platform_without_a_session_never_launches_a_browser(tmp_path):
    launch = _Launch(_Context())

    result = asyncio.run(
        health.check_platform(
            "mastodon",
            profile_dir=tmp_path / "profiles" / "mastodon",
            provider_factory=launch,
        )
    )

    assert result["live"] is None
    assert result["reason"] == "no session - connect first"
    assert launch.calls == []


def test_an_accepted_cookie_is_live(tmp_path):
    profile = _profile(tmp_path, "threads")
    launch = _Launch(_Context(_Response(200)))

    result = asyncio.run(
        health.check_platform("threads", profile_dir=profile, provider_factory=launch)
    )

    assert result["live"] is True
    assert result["reason"] == "HTTP 200"
    assert launch.calls[0][1]["headless"] is True
    assert launch.context.request.urls == ["https://www.threads.com/settings"]


def test_a_login_redirect_needs_a_refresh(tmp_path):
    profile = _profile(tmp_path, "linkedin")
    launch = _Launch(
        _Context(
            _Response(302, "https://www.linkedin.com/uas/login?session_redirect=x")
        )
    )

    result = asyncio.run(
        health.check_platform("linkedin", profile_dir=profile, provider_factory=launch)
    )

    assert result["live"] is False
    assert result["reason"].startswith("login redirect")


def test_a_return_path_bounce_needs_a_refresh(tmp_path):
    """Facebook rejects a stale session by bouncing to index.php?next=<target>."""
    profile = _profile(tmp_path, "facebook_pages")
    launch = _Launch(
        _Context(
            _Response(
                302,
                "https://www.facebook.com/index.php?next=https%3A%2F%2Fwww.facebook.com%2Fbookmarks",
            )
        )
    )

    result = asyncio.run(
        health.check_platform(
            "facebook_pages",
            profile_dir=profile,
            provider_factory=launch,
            dom_timeout=0,
        )
    )

    assert result["live"] is False
    assert result["reason"].startswith("login redirect")


@pytest.mark.parametrize(("shell", "live"), [("signed_in", True), ("guest", False)])
def test_facebook_reads_its_shell_before_the_http_probe(tmp_path, shell, live):
    """A direct request answers 400 (Dec 2026); the rendered shell decides."""
    profile = _profile(tmp_path, "facebook_pages")
    launch = _Launch(_Context(_Response(400), shell=shell))

    result = asyncio.run(
        health.check_platform(
            "facebook_pages", profile_dir=profile, provider_factory=launch
        )
    )

    assert result["live"] is live
    assert launch.context.request.urls == []


def test_a_redirect_that_is_not_a_login_is_inconclusive(tmp_path):
    profile = _profile(tmp_path, "facebook_pages")
    launch = _Launch(_Context(_Response(302, "https://www.facebook.com/")))

    result = asyncio.run(
        health.check_platform(
            "facebook_pages",
            profile_dir=profile,
            provider_factory=launch,
            dom_timeout=0,
        )
    )

    assert result["live"] is None
    assert "unexpected redirect" in result["reason"]


def test_a_blocked_probe_is_inconclusive_not_needs_refresh(tmp_path):
    profile = _profile(tmp_path, "x")
    launch = _Launch(_Context(_Response(403), shell="unknown"))

    result = asyncio.run(
        health.check_platform(
            "x", profile_dir=profile, provider_factory=launch, dom_timeout=0
        )
    )

    assert result["live"] is None
    assert "403" in result["reason"]


def test_x_guest_shell_needs_a_refresh(tmp_path):
    profile = _profile(tmp_path, "x")
    launch = _Launch(_Context(shell="guest"))

    result = asyncio.run(
        health.check_platform("x", profile_dir=profile, provider_factory=launch)
    )

    assert result["live"] is False
    assert result["reason"] == "signed-out shell"


def test_x_signed_in_shell_is_live(tmp_path):
    profile = _profile(tmp_path, "x")
    launch = _Launch(_Context(shell="signed_in"))

    result = asyncio.run(
        health.check_platform("x", profile_dir=profile, provider_factory=launch)
    )

    assert result["live"] is True
    assert result["reason"] == "signed-in shell"


def test_bluesky_reads_the_signed_in_shell(tmp_path):
    profile = _profile(tmp_path, "bluesky")
    launch = _Launch(_Context(shell=True))

    result = asyncio.run(
        health.check_platform("bluesky", profile_dir=profile, provider_factory=launch)
    )

    assert result["live"] is True
    assert launch.context.request.urls == []
    assert launch.context.page.visited == "https://bsky.app"


def test_bluesky_without_the_shell_is_inconclusive(tmp_path):
    """A shell that never settles proves nothing: probe again (audit B14)."""
    profile = _profile(tmp_path, "bluesky")
    launch = _Launch(_Context(shell=None))

    result = asyncio.run(
        health.check_platform(
            "bluesky", profile_dir=profile, provider_factory=launch, dom_timeout=0
        )
    )

    assert result["live"] is None
    assert "signed-in shell not detected" in result["reason"]


def test_check_all_skips_unconnected_platforms_and_keeps_registry_order(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        health.settings,
        "profile_dir",
        lambda platform: tmp_path / "profiles" / platform,
    )
    profiles = {
        "x": _profile(tmp_path, "x"),
        "mastodon": _profile(tmp_path, "mastodon"),
    }
    launch = _Launch(_Context(_Response(200)))

    results = asyncio.run(
        health.check_all(
            platforms=["x", "mastodon", "threads"],
            provider_factory=launch,
            dom_timeout=0,
        )
    )

    assert [row["platform"] for row in results] == ["x", "mastodon", "threads"]
    assert results[2]["reason"] == "no session - connect first"
    assert sorted(call[0] for call in launch.calls) == sorted(
        str(path) for path in profiles.values()
    )


def test_health_endpoint_returns_each_verdict(client, monkeypatch):
    async def fake_check_all():
        return [
            {
                "platform": "mastodon",
                "profile_path": "/tmp/p",
                "checked_at": "t",
                "live": True,
                "reason": "HTTP 200",
            }
        ]

    monkeypatch.setattr(connections_router, "check_all", fake_check_all)

    assert client.get("/api/connections/health").status_code == 405
    response = client.post("/api/connections/health")

    assert response.status_code == 200
    assert response.json()["results"][0]["live"] is True


def test_cli_health_prints_verdicts_and_fails_on_a_stale_session(monkeypatch, capsys):
    async def fake_check_all(platforms=None):
        return [
            {"platform": "mastodon", "live": True, "reason": "HTTP 200"},
            {"platform": "x", "live": False, "reason": "signed-out shell"},
        ]

    monkeypatch.setattr(cli_platforms, "check_all", fake_check_all)
    args = cli_main.parse_args(["health"])

    with pytest.raises(SystemExit) as exit_info:
        args.func(args)

    assert exit_info.value.code == 1
    out = capsys.readouterr().out
    assert "mastodon" in out and "live" in out
    assert "needs refresh" in out


def test_cli_health_json_mode_reports_live(monkeypatch, capsys):
    async def fake_check_all(platforms=None):
        return [{"platform": "mastodon", "live": True, "reason": "HTTP 200"}]

    monkeypatch.setattr(cli_platforms, "check_all", fake_check_all)
    args = cli_main.parse_args(["health", "--json"])

    args.func(args)

    assert json.loads(capsys.readouterr().out) == [
        {"platform": "mastodon", "live": True, "reason": "HTTP 200"}
    ]
