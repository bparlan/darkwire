"""A fresh copy: set up, started, asked, stopped, by its commands alone.

The program runs from a folder of its own with an empty home, so neither this
repository's ``.env`` nor the operator's is ever read, and no port of theirs used.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    folder = tmp_path / "copy"
    folder.mkdir()
    for name in ("src", "frontend"):
        shutil.copytree(
            REPO / name, folder / name, ignore=shutil.ignore_patterns("__pycache__")
        )
    shutil.copy(REPO / ".env.example", folder)
    return folder


def _run(folder: Path, command: str, **more: str) -> tuple[int, dict[str, Any], str]:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(folder.parent),
        "PYTHONPATH": str(folder / "src"),
        "AUTONOMEDIA_LLM": "off",
        **more,
    }
    done = subprocess.run(
        [sys.executable, "-m", "autonomedia.cli.main", command],
        cwd=folder,
        env=env,
        capture_output=True,
        text=True,
        timeout=100,
    )
    return done.returncode, json.loads(done.stdout), done.stderr


def _health(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(f"{url}/api/health", timeout=5) as answer:
        return dict(json.loads(answer.read()))


def test_a_fresh_copy_is_set_up_started_and_stopped(copy: Path) -> None:
    code, early, _ = _run(copy, "start")
    assert code == 5 and "not set up" in early["error"]["message"]

    code, made, said = _run(copy, "setup")
    assert code == 0 and made["ok"] and made["changed"]
    assert (made["env"], made["database"]) == ("created", "created")
    assert made["folder"] == str(copy)
    assert said == ""  # no line per migration
    env = copy / ".env"
    assert env.stat().st_mode & 0o777 == 0o600
    assert f"\nAUTONOMEDIA_PORT={made['port']}\n" in env.read_text()

    before = env.read_text()
    code, again, _ = _run(copy, "setup")
    assert code == 0 and again["changed"] is False and again["port"] == made["port"]
    assert env.read_text() == before

    code, off, _ = _run(copy, "status")
    assert code == 0 and off["running"] is False

    try:
        code, up, _ = _run(copy, "start")
        assert code == 0 and up["changed"], up
        assert up["url"] == made["url"]
        assert _health(up["url"])["db"] == "ok"
        code, twice, _ = _run(copy, "start")
        assert code == 0 and twice["changed"] is False and twice["pid"] == up["pid"]
        code, on, _ = _run(copy, "status")
        assert on["running"] and on["healthy"] and on["started_by"] == "command"
    finally:
        code, down, _ = _run(copy, "stop")
    assert code == 0 and down == {"ok": True, "changed": True, "running": False}
    code, still, _ = _run(copy, "stop")
    assert code == 0 and still["changed"] is False


def test_a_taken_port_is_refused_and_its_program_left_alone(copy: Path) -> None:
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        _run(copy, "setup")
        code, answer, _ = _run(copy, "start", AUTONOMEDIA_PORT=str(port))
        assert code == 5 and answer["error"]["code"] == "conflict"
        assert f"port {port} is taken" in answer["error"]["message"]
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    assert _run(copy, "status")[1]["running"] is False
