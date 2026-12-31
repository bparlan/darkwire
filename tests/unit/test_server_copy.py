"""M44S1: a copy on a server never posts by itself, and nobody else reaches it.

* "Live" counts only on the machine where the operator switched it on.
* A copy that moved away publishes nothing; what moved does not carry the mark.
* With a socket there is no port, and only a private folder will do.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from autonomedia.browser.provider import BrowserMissing, BrowserProvider
from autonomedia.cli import main as cli
from autonomedia.core import backup
from autonomedia.core.config import registry, settings
from autonomedia.core.config.registry import SettingsError
from autonomedia.scheduler.modes import effective_mode, set_mode
from autonomedia.web import main as web_main
from autonomedia.web import ping
from autonomedia.web.app import app

ROOT = Path(__file__).resolve().parents[2]


# --- live counts only here -----------------------------------------------------------
def test_live_does_not_travel_with_the_database(monkeypatch):
    set_mode("live")
    assert effective_mode() == "live"
    monkeypatch.setenv(registry.PLACE_ENV, "server")
    assert registry.resolve("scheduler_mode") == ("dry", "other_place")
    set_mode("live")  # the operator, on the server
    assert effective_mode() == "live"
    # And back again: the database comes home, and rehearses there.
    monkeypatch.delenv(registry.PLACE_ENV)
    assert effective_mode() == "dry"


def test_a_database_from_before_this_rule_rehearses_on_a_server(monkeypatch):
    from autonomedia.core import database

    database.write_settings({"scheduler_mode": json.dumps("live")})
    assert effective_mode() == "live"
    monkeypatch.setenv(registry.PLACE_ENV, "server")
    assert effective_mode() == "dry"


@pytest.mark.parametrize("mode", ["off", "dry"])
def test_the_other_modes_stay_as_they_are(monkeypatch, mode):
    set_mode(mode)
    monkeypatch.setenv(registry.PLACE_ENV, "server")
    assert registry.resolve("scheduler_mode") == (mode, "db")


def test_the_dashboard_says_which_copy_it_is(monkeypatch):
    set_mode("live")
    monkeypatch.setenv(registry.PLACE_ENV, "server")
    with TestClient(app) as client:
        rail = client.get("/api/rail").json()
        rows = client.get("/api/settings").json()["settings"]
    assert (rail["place"], rail["moved"]) == ("server", False)
    assert rail["mode"] == {"value": "dry", "source": "other_place"}
    # The marks are no settings: neither shown nor changeable as one.
    assert not {registry.LIVE_PLACE_KEY, registry.MOVED_KEY} & {r["key"] for r in rows}
    with pytest.raises(SettingsError):
        registry.save({registry.LIVE_PLACE_KEY: "server"})


# --- moving out ----------------------------------------------------------------------
def _cli(monkeypatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["autonomedia-ideas", *args])
    cli.main()


def test_the_copy_left_behind_publishes_nothing(monkeypatch, capsys):
    registry.save({"publish_enabled": True})
    set_mode("live")
    _cli(monkeypatch, "move-out")
    path = Path(capsys.readouterr().out.splitlines()[0])
    assert registry.resolve("publish_enabled") == (False, "moved")
    with pytest.raises(SettingsError, match="moved to another machine"):
        registry.save({"publish_enabled": True})

    # What moved: the operator's settings, without the mark.
    backup.restore(path)
    assert not registry.moved() and settings.publish_enabled
    registry.set_moved(True)
    _cli(monkeypatch, "move-out", "--undo")
    assert settings.publish_enabled


def test_moving_out_waits_for_the_app_to_stop(monkeypatch, capsys):
    from autonomedia.core.instance import instance_lock

    with instance_lock(role="app"), pytest.raises(SystemExit):
        _cli(monkeypatch, "move-out")
    assert "stop it first" in capsys.readouterr().err and not registry.moved()


# --- no port -------------------------------------------------------------------------
@pytest.fixture
def folder():
    # A Unix socket's path has about 100 characters at most.
    path = Path(f"/tmp/dw{os.getpid()}")  # noqa: S108
    path.mkdir(mode=0o700)
    yield path
    for child in path.iterdir():
        child.unlink()
    path.rmdir()


def _serve(monkeypatch, path: Path) -> dict:
    seen: dict = {}
    monkeypatch.setenv("AUTONOMEDIA_SOCKET", str(path))
    monkeypatch.setattr(uvicorn, "run", lambda _app, **given: seen.update(given))
    before = os.umask(0o022)
    try:
        web_main.main()
        seen["umask"] = os.umask(0o022)
    finally:
        os.umask(before)
        app.state.run_scheduler = False
    return seen


def test_with_a_socket_there_is_no_port(monkeypatch, folder):
    # Also when an address is set by mistake.
    monkeypatch.setenv("AUTONOMEDIA_HOST", "0.0.0.0")  # noqa: S104
    leftover = socket.socket(socket.AF_UNIX)
    leftover.bind(str(folder / "s"))
    leftover.close()
    seen = _serve(monkeypatch, folder / "s")
    assert seen["uds"] == str(folder / "s") and "host" not in seen
    assert seen["umask"] == web_main.PRIVATE_UMASK
    assert not (folder / "s").exists()  # the leftover is gone


@pytest.mark.parametrize("rights", [0o755, 0o710, 0o701])
def test_a_folder_others_can_open_is_refused(monkeypatch, folder, rights, capsys):
    folder.chmod(rights)
    with pytest.raises(SystemExit) as refused:
        _serve(monkeypatch, folder / "s")
    assert refused.value.code == 2 and "chmod 700" in capsys.readouterr().err


def test_a_real_file_is_never_removed(monkeypatch, folder):
    (folder / "s").write_text("mine")
    _serve(monkeypatch, folder / "s")
    assert (folder / "s").read_text() == "mine"


def test_the_health_check_asks_the_socket(monkeypatch, folder, tmp_path):
    path = folder / "s"
    monkeypatch.setenv("AUTONOMEDIA_SOCKET", str(path))
    assert ping.ping() == "no answer: FileNotFoundError"
    env = {**os.environ, "AUTONOMEDIA_DB_PATH": str(tmp_path / "ping.db")}
    server = subprocess.Popen(
        [
            *(sys.executable, "-m", "uvicorn", "autonomedia.web.app:app"),
            *("--uds", str(path), "--log-level", "critical"),
        ],
        env=env,
        cwd=ROOT,
    )
    try:
        deadline = time.monotonic() + 20
        while (problem := ping.ping()) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert problem is None
    finally:
        server.terminate()
        server.wait(timeout=10)


# --- no browser ----------------------------------------------------------------------
async def test_a_missing_browser_is_said_plainly(monkeypatch, tmp_path):
    class Chromium:
        async def launch_persistent_context(self, **_):
            raise RuntimeError("BrowserType.launch: Executable doesn't exist at /x")

    class Started:
        chromium = Chromium()

        async def stop(self):
            return None

    class Playwright:
        async def start(self):
            return Started()

    monkeypatch.setattr(
        "autonomedia.browser.provider.async_playwright", lambda: Playwright()
    )
    with pytest.raises(BrowserMissing, match="no browser is installed here"):
        async with BrowserProvider(str(tmp_path)):
            pass


# --- the container's files -----------------------------------------------------------
def test_the_container_opens_no_port_and_holds_no_secret():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    lines = [line.split("#")[0] for line in compose.splitlines()]
    text = "\n".join(lines)
    for never in ("ports:", "expose:", "network_mode", "privileged", "docker.sock"):
        assert never not in text
    for always in (
        *("read_only: true", "cap_drop: [ALL]", "no-new-privileges:true"),
        *("mem_limit:", "AUTONOMEDIA_PLACE: server"),
        "AUTONOMEDIA_SAFE_MODE: ${AUTONOMEDIA_SAFE_MODE:-1}",
    ):
        assert always in text
    # The AI is off until the operator switches it on; its address is theirs.
    assert "AUTONOMEDIA_LLM: ${AUTONOMEDIA_LLM:-off}" in text
    assert "FREELLMAPI_BASE_URL: ${FREELLMAPI_BASE_URL:-}" in text
    # A key that cannot be replaced never goes to a server.
    assert "NOSTR" not in text and "LENS" not in text
    # Every secret is only a name, with nothing as its default.
    for name in re.findall(r"^\s+(\w*(?:KEY|TOKEN|UUID|SECRET)\w*):", text, re.M):
        assert f"{name}: ${{{name}:-}}" in text

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "\nEXPOSE" not in dockerfile and "\nUSER 10001:10001\n" in dockerfile
    for image in re.findall(r"^FROM (\S+)", dockerfile, re.M):
        assert re.fullmatch(r"\S+:[\d.]+\S*@sha256:[0-9a-f]{64}", image), image
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert next(line for line in ignored if line and line[0] != "#") == "*"
    assert "**/.env" in ignored
