"""Self-contained server lifecycle for Playwright use-case E2E tests.

Starts the FastAPI app on a free port in a session-scoped subprocess so the
suite needs no manual `just serve` step. Polls /api/health until ready.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from autonomedia.core.config.settings import documented_names

# `pytest-playwright` registers itself through its entry point; declaring it in
# a non-root conftest is rejected by pytest 9.
REPO_ROOT = Path(__file__).resolve().parents[3]
# Never inherited from the shell that runs pytest (audit v2.0 F1): anything
# that looks like a credential, besides every documented Darkwire setting.
SECRET_MARKERS = ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "SIGNER")


def _server_env(profiles: Path) -> dict[str, str]:
    """The shell's environment without the operator's settings or secrets."""
    documented = documented_names()
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in documented
        and not name.endswith("_BROWSER_DATA_DIR")
        and not any(marker in name for marker in SECRET_MARKERS)
    }
    # Signed-in browser profiles stay the operator's: the server gets an empty
    # temp root, and never reads the home env file either.
    env["BROWSER_DATA_DIR"] = str(profiles)
    env["AUTONOMEDIA_HOME_ENV"] = "/nonexistent/darkwire-e2e.env"
    return env


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_health(port: int, timeout: float = 20.0) -> str:
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/health", timeout=2
            ) as resp:
                if resp.status == 200:
                    return f"http://127.0.0.1:{port}"
        except Exception as exc:  # noqa: BLE001 - poll loop
            last = exc
        time.sleep(0.2)
    raise RuntimeError(f"Server did not become healthy on port {port}: {last}")


@contextmanager
def _server(app: str, log_name: str, profiles: Path) -> Iterator[str]:
    """Launch uvicorn in a subprocess; yield base URL; terminate after."""
    port = _free_port()
    db_path = REPO_ROOT / "runtime" / "tmp" / f"e2e-{port}.db"
    env = _server_env(profiles)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT / "src"), str(REPO_ROOT)])
    env["AUTONOMEDIA_DB_PATH"] = str(db_path)
    # The session-scoped server starts before function-scoped autouse fixtures,
    # so tests/conftest.py's LLM kill switch never reaches this subprocess.
    env["AUTONOMEDIA_LLM"] = "off"
    env["POSTING_WINDOWS"] = "any"  # the queue must not depend on the hour
    # Log to a file, never a pipe: uvicorn's access log would fill an unread
    # pipe and block the server mid-suite.
    log_path = REPO_ROOT / "runtime" / "tmp" / log_name
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            app,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        yield _wait_for_health(port)
    finally:
        if proc.poll() is None:
            try:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        log_file.close()
        for suffix in ("", "-wal", "-shm"):
            Path(f"{db_path}{suffix}").unlink(missing_ok=True)


@pytest.fixture(scope="session")
def dashboard_base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The dashboard, with an empty database."""
    profiles = tmp_path_factory.mktemp("e2e-profiles")
    with _server("autonomedia.web.app:app", "e2e-uvicorn.log", profiles) as url:
        yield url


@pytest.fixture(scope="session")
def telegram_base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The dashboard with a pretend Telegram (``tests.fake_telegram_app``)."""
    profiles = tmp_path_factory.mktemp("e2e-telegram-profiles")
    with _server("tests.fake_telegram_app:app", "e2e-telegram.log", profiles) as url:
        yield url


@pytest.fixture(scope="session")
def publishing_base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The dashboard with a pretend GitHub and website (``tests.fake_site_app``)."""
    profiles = tmp_path_factory.mktemp("e2e-site-profiles")
    with _server("tests.fake_site_app:app", "e2e-site.log", profiles) as url:
        yield url


@pytest.fixture(scope="session")
def dashboard_db_path(dashboard_base_url: str) -> Path:
    """The SQLite file the session server writes to."""
    port = int(dashboard_base_url.rsplit(":", 1)[1])
    return REPO_ROOT / "runtime" / "tmp" / f"e2e-{port}.db"
