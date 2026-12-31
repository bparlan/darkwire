"""Set this copy up, start it in the background, stop it, and say how it is.

For who has no dashboard yet: a person with a terminal, or an agent helping one.
Every function answers with a plain dict and raises :class:`ServiceError` for a
refusal; the commands in ``cli/commands/service.py`` print them as JSON.

Nothing here touches a program it cannot prove to be this copy's: the proof is the
instance lock beside the database, which the kernel gives back when its holder ends.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from autonomedia.core.config import PROJECT_ROOT, load_settings, settings
from autonomedia.core.config.settings import home_env_path
from autonomedia.core.instance import holder
from autonomedia.core.netutil import port_is_free

FIRST_PORT = 8000
LAST_PORT = 8099
#: ``launched_by`` of an app that :func:`start` started: the only one :func:`stop`
#: ends.
COMMAND = "command"
START_WAIT_SECONDS = 90.0  # the first start may migrate a large database
#: Longer than the app's own grace for a post on its way (60 s).
STOP_WAIT_SECONDS = 75.0
POLL_SECONDS = 0.25
APP = "app"
NEXT = "uv run autonomedia-ideas start"
_PORT_LINE = re.compile(r"^AUTONOMEDIA_PORT=.*$", re.MULTILINE)


class ServiceError(Exception):
    """A refusal, with a code of ``actions.ERROR_CODES`` and what to do."""

    def __init__(self, code: str, message: str, hint: str) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint

    def as_dict(self) -> dict[str, str]:
        """The error as the JSON answer holds it."""
        return {"code": self.code, "message": str(self), "hint": self.hint}


def url() -> str:
    """Where the dashboard of this copy answers."""
    return f"http://{settings.host}:{settings.port}"


def start_log() -> Path:
    """What the app says before its own log is open; written anew by each start."""
    return PROJECT_ROOT / "storage" / "logs" / "start.log"


def free_port() -> int:
    """The first port from 8000 up that nobody uses."""
    for port in range(FIRST_PORT, LAST_PORT + 1):
        if port_is_free(port):
            return port
    raise ServiceError(
        "conflict",
        f"no free port from {FIRST_PORT} to {LAST_PORT}",
        "write a free one as AUTONOMEDIA_PORT in .env",
    )


def _write_env(path: Path) -> bool:
    """``.env`` from the example, with a free port; ``False`` when there is one."""
    if path.exists():
        return False
    example = (path.parent / ".env.example").read_text(encoding="utf-8")
    text = _PORT_LINE.sub(f"AUTONOMEDIA_PORT={free_port()}", example, count=1)
    try:
        # Readable by its owner alone from the first byte: keys will stand in it.
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.write(text)
    return True


def setup(root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Make ``.env`` and the database of a fresh copy; what exists stays as it is."""
    from autonomedia.core.database import init_db

    wrote_env = _write_env(root / ".env")
    load_settings()
    made_database = not settings.db_path.exists()
    if made_database:
        init_db().close()
    home = home_env_path()
    return {
        "changed": wrote_env or made_database,
        "folder": str(root),
        "port": settings.port,
        "url": url(),
        "env": "created" if wrote_env else "kept",
        "database": "created" if made_database else "kept",
        "also_reads": str(home) if home.is_file() else None,
        "next": NEXT,
    }


def status() -> dict[str, Any]:
    """Whether this copy runs, where, and who started it."""
    from autonomedia.web.ping import ping

    found = holder()
    if found is None:
        return {"running": False, "url": url(), "folder": str(PROJECT_ROOT)}
    problem = ping() if found.get("role") == APP else None
    return {
        "running": True,
        "healthy": problem is None,
        **({"problem": problem} if problem else {}),
        "url": _address(found),
        "folder": str(PROJECT_ROOT),
        "pid": found["pid"],
        "role": found.get("role"),
        "started_by": found.get("launched_by") or "hand",
        "started_at": found.get("started_at"),
    }


def _address(found: dict[str, Any]) -> str | None:
    address = found.get("url")
    return str(address).rstrip("/") if address else None


def _last_words(log: Path) -> str:
    """The last line the app wrote before it ended, without its JSON dress."""
    try:
        lines = [line for line in log.read_text("utf-8").splitlines() if line.strip()]
    except OSError:
        return ""
    if not lines:
        return ""
    with contextlib.suppress(ValueError):
        said = json.loads(lines[-1])
        if isinstance(said, dict):
            cause = str(said.get("exception") or "").strip().splitlines()
            return ": ".join(filter(None, [said.get("message"), *cause[-1:]]))
    return lines[-1]


def start() -> dict[str, Any]:
    """Start the dashboard and the scheduler in the background and wait for them."""
    if not (PROJECT_ROOT / ".env").exists():
        raise ServiceError(
            "conflict",
            "this copy is not set up yet",
            "run: uv run autonomedia-ideas setup",
        )
    if settings.socket_path is not None:
        raise ServiceError(
            "conflict",
            "this copy listens on a socket (AUTONOMEDIA_SOCKET); its server starts it",
            "see docs/deployment_guide.md",
        )
    found = holder()
    if found is not None:
        if found.get("role") != APP:
            raise ServiceError(
                "conflict",
                f"another part of this copy is at work: {found.get('role')}",
                "wait until it is done, or end it where it was started",
            )
        return {"changed": False, "url": _address(found), "pid": found["pid"]}
    if not port_is_free(settings.port, settings.host):
        raise ServiceError(
            "conflict",
            f"port {settings.port} is taken by another program",
            "leave that program alone; write a free port as AUTONOMEDIA_PORT in .env",
        )
    log = start_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "autonomedia.web.main"],
            cwd=PROJECT_ROOT,
            env={**os.environ, "AUTONOMEDIA_LAUNCHED_BY": COMMAND},
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # it stays when the terminal or the agent goes
        )
    _wait_until_up(process, log)
    return {"changed": True, "url": url(), "pid": process.pid, "log": str(log)}


def _wait_until_up(process: subprocess.Popen[bytes], log: Path) -> None:
    from autonomedia.web.ping import ping

    until = time.monotonic() + START_WAIT_SECONDS
    while time.monotonic() < until:
        if process.poll() is not None:
            raise ServiceError(
                "conflict", _last_words(log) or "it ended at once", f"see {log}"
            )
        if ping() is None:
            return
        time.sleep(POLL_SECONDS)
    process.terminate()
    raise ServiceError(
        "conflict",
        f"it did not answer within {START_WAIT_SECONDS:.0f} seconds, so it was ended",
        f"see {log}",
    )


def stop() -> dict[str, Any]:
    """End the app that :func:`start` started; a post on its way is finished first."""
    found = holder()
    if found is None:
        return {"changed": False, "running": False}
    pid = found["pid"]
    if found.get("launched_by") != COMMAND:
        raise ServiceError(
            "refused",
            f"this copy runs (pid {pid}), but the command start did not start it",
            "end it where it was started: Ctrl-C in its terminal, or "
            "just uninstall-agent",
        )
    os.kill(pid, signal.SIGTERM)
    until = time.monotonic() + STOP_WAIT_SECONDS
    while time.monotonic() < until:
        if holder() is None:
            return {"changed": True, "running": False}
        time.sleep(POLL_SECONDS)
    raise ServiceError(
        "conflict",
        f"it was asked to end, but still runs (pid {pid})",
        "it may be finishing a post; ask again with status",
    )


__all__ = [
    "ServiceError",
    "free_port",
    "setup",
    "start",
    "start_log",
    "status",
    "stop",
    "url",
]
