"""``python -m autonomedia.web.ping``: is the app here alive and its database readable?

For a container's health check: it asks the running app on its socket or port,
sends nothing else anywhere, and exits 0 or 1.
"""

from __future__ import annotations

import http.client
import json
import socket
import sys

from autonomedia.core.config import load_settings, settings

TIMEOUT_SECONDS = 5


class _SocketConnection(http.client.HTTPConnection):
    """HTTP over a Unix socket."""

    def __init__(self, path: str) -> None:
        super().__init__("127.0.0.1", timeout=TIMEOUT_SECONDS)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(TIMEOUT_SECONDS)
        self.sock.connect(self._path)


def ping() -> str | None:
    """What is wrong, or ``None`` when the app answers and its database is fine."""
    path = settings.socket_path
    connection = (
        _SocketConnection(str(path))
        if path is not None
        else http.client.HTTPConnection(
            settings.host, settings.port, timeout=TIMEOUT_SECONDS
        )
    )
    try:
        connection.request("GET", "/api/health")
        answer = connection.getresponse()
        found = json.loads(answer.read())
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return f"no answer: {type(exc).__name__}"
    finally:
        connection.close()
    if answer.status != 200 or found.get("db") != "ok":
        return f"status {answer.status}, database {found.get('db')}"
    return None


def main() -> None:
    """Exit 0 when healthy, else say why and exit 1."""
    load_settings()
    if problem := ping():
        sys.stderr.write(f"{problem}\n")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
