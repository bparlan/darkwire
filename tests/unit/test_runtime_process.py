"""P0.3: one process, one instance, any working directory.

``autonomedia`` runs the web app and the scheduler loop together; a lock next
to the database lets exactly one scheduler-owning process run per database;
and every default path is anchored to the project, so a login agent started
from ``/`` opens the real database instead of creating an empty one.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import socket
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from autonomedia import scheduler
from autonomedia.core import instance
from autonomedia.core.config import PROJECT_ROOT, settings
from autonomedia.core.platform import base as platform_base
from autonomedia.publish import browser_flow as publish_mod
from autonomedia.scheduler import __main__ as scheduler_entry
from autonomedia.web import main as web_main
from autonomedia.web.app import app

REPO_ROOT = Path(__file__).resolve().parents[2]


# --- paths -------------------------------------------------------------------
def test_project_root_is_the_repository():
    assert REPO_ROOT == PROJECT_ROOT


def test_default_paths_do_not_depend_on_the_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTONOMEDIA_DB_PATH", raising=False)
    monkeypatch.delenv("BROWSER_DATA_DIR", raising=False)

    assert settings.db_path == PROJECT_ROOT / "runtime" / "autonomedia.db"
    assert settings.browser_data_dir == PROJECT_ROOT / "runtime" / "browser_profiles"
    assert platform_base.EVIDENCE_DIR == PROJECT_ROOT / "storage" / "screenshots"
    assert publish_mod.SCREENSHOT_DIR == PROJECT_ROOT / "storage" / "screenshots"


def test_relative_env_paths_resolve_against_the_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", "runtime/other.db")
    monkeypatch.setenv("MASTODON_BROWSER_DATA_DIR", str(tmp_path / "abs"))

    assert settings.db_path == PROJECT_ROOT / "runtime" / "other.db"
    assert settings.profile_dir("mastodon") == tmp_path / "abs"


def test_dashboard_serves_from_any_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = TestClient(app)

    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200


# --- instance lock -----------------------------------------------------------
def test_second_instance_is_refused_with_the_owner(tmp_path):
    lock = tmp_path / "autonomedia.lock"
    with instance.instance_lock(lock, role="app", url="http://127.0.0.1:8000/"):
        payload = json.loads(lock.read_text(encoding="utf-8"))
        assert payload["pid"] == os.getpid()
        assert payload["role"] == "app"
        with (
            pytest.raises(instance.AlreadyRunning) as refused,
            instance.instance_lock(lock, role="scheduler"),
        ):
            pass
        # The refusal points at the running owner, not at the refused caller.
        assert str(os.getpid()) in str(refused.value)
        assert "http://127.0.0.1:8000/" in str(refused.value)
    with instance.instance_lock(lock, role="scheduler"):
        pass  # released on exit, so the next owner gets it


def test_lock_lives_next_to_the_database(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "x" / "app.db"))
    assert instance.lock_path() == tmp_path / "x" / "autonomedia.lock"


# --- one process -------------------------------------------------------------
def test_main_takes_the_lock_then_serves_with_the_scheduler(tmp_path, monkeypatch):
    calls: dict = {}

    def fake_run(target, host, port, **kwargs):
        calls["owner"] = json.loads(instance.lock_path().read_text())["role"]
        calls["scheduler"] = target.state.run_scheduler
        calls["bind"] = (host, port)
        calls["uvicorn_logging"] = kwargs.get("log_config", "uvicorn default")
        calls["log_file"] = [
            handler.baseFilename
            for handler in logging.getLogger().handlers
            if isinstance(handler, RotatingFileHandler)
        ]

    monkeypatch.setattr(web_main.uvicorn, "run", fake_run)
    monkeypatch.setattr(web_main, "load_settings", lambda: settings)
    # The operator's own copy may hold the port while the tests run.
    monkeypatch.setattr(web_main, "port_is_free", lambda port, host: True)

    web_main.main()

    assert calls == {
        "owner": "app",
        "scheduler": True,
        "bind": ("127.0.0.1", 8000),
        "uvicorn_logging": None,  # uvicorn lines go through the JSON handlers
        "log_file": [str(settings.log_file)],
    }
    app.state.run_scheduler = False


def test_a_taken_port_is_said_plainly_and_left_alone(monkeypatch, capsys):
    served = []
    monkeypatch.setattr(web_main.uvicorn, "run", lambda *a, **k: served.append(a))
    monkeypatch.setattr(web_main, "load_settings", lambda: settings)
    monkeypatch.setattr(web_main, "runtime_logging", lambda: None)
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        monkeypatch.setenv("AUTONOMEDIA_PORT", str(port))
        with pytest.raises(SystemExit) as ended:
            web_main.main()
    app.state.run_scheduler = False
    assert ended.value.code == 1 and served == []
    said = capsys.readouterr().err
    assert f"Port {port} is taken by another program" in said


def test_main_exits_when_another_instance_runs(monkeypatch, capsys):
    monkeypatch.setattr(web_main, "load_settings", lambda: settings)
    monkeypatch.setattr(web_main.uvicorn, "run", lambda *a, **k: pytest.fail("ran"))

    with (
        instance.instance_lock(instance.lock_path(), role="app"),
        pytest.raises(SystemExit) as stop,
    ):
        web_main.main()

    assert stop.value.code == 1
    assert "already running" in capsys.readouterr().err


def test_standalone_scheduler_refuses_while_the_app_runs(monkeypatch, capsys):
    monkeypatch.setattr(scheduler_entry, "load_settings", lambda: settings)

    async def never(**_kwargs):
        pytest.fail("loop started")

    monkeypatch.setattr(scheduler.loop, "run_scheduler", never)
    with (
        instance.instance_lock(instance.lock_path(), role="app"),
        pytest.raises(SystemExit) as stop,
    ):
        scheduler_entry.main()

    assert stop.value.code == 1
    assert "already running" in capsys.readouterr().err


def test_lifespan_starts_and_stops_the_loop_only_when_asked(monkeypatch):
    seen: list[str] = []

    async def fake_loop(*, stop: asyncio.Event, **_kwargs) -> None:
        seen.append("started")
        await stop.wait()
        seen.append("stopped")

    monkeypatch.setattr(scheduler, "run_scheduler", fake_loop)

    with TestClient(app):
        pass
    assert seen == []  # plain app (tests, E2E uvicorn): no scheduler

    app.state.run_scheduler = True
    try:
        with TestClient(app):
            assert seen == ["started"]
    finally:
        app.state.run_scheduler = False
    assert seen == ["started", "stopped"]


async def test_loop_returns_promptly_when_stopped(monkeypatch):
    monkeypatch.setenv("SCHEDULER_MODE", "off")
    stop = asyncio.Event()
    loop = asyncio.create_task(scheduler.run_scheduler(stop=stop))
    await asyncio.sleep(0.05)

    started = time.monotonic()
    stop.set()
    await asyncio.wait_for(loop, timeout=2)

    assert time.monotonic() - started < 1  # not a full 60 s tick


# --- login agent -------------------------------------------------------------
def _launch_agent_module():
    path = REPO_ROOT / "scripts" / "launch_agent.py"
    spec = importlib.util.spec_from_file_location("launch_agent", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_login_agent_runs_the_app_from_the_project():
    agent = _launch_agent_module()
    plist = agent.build_plist(REPO_ROOT, Path("/opt/homebrew/bin/uv"))

    assert plist["Label"] == agent.LABEL
    assert plist["ProgramArguments"] == [
        "/opt/homebrew/bin/uv",
        "run",
        "--project",
        str(REPO_ROOT),
        "autonomedia",
    ]
    assert plist["WorkingDirectory"] == str(REPO_ROOT)
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False}  # restart on crash only
    assert plist["StandardErrorPath"].startswith(str(REPO_ROOT / "storage" / "logs"))
    assert "/opt/homebrew/bin" in plist["EnvironmentVariables"]["PATH"]
    assert plist["EnvironmentVariables"]["AUTONOMEDIA_LAUNCHED_BY"] == "launchd"


def test_login_agent_avoids_versioned_tool_paths(tmp_path):
    agent = _launch_agent_module()
    shims = tmp_path / "shims"
    shims.mkdir()
    (shims / "uv").touch()
    versioned = Path("/u/.local/share/mise/installs/uv/0.13.10/uv")

    assert agent.stable_uv(versioned, shims) == shims / "uv"
    assert agent.stable_uv(Path("/opt/homebrew/bin/uv"), shims) == Path(
        "/opt/homebrew/bin/uv"
    )
    assert agent.stable_uv(versioned, tmp_path / "none") == versioned
