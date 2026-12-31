# src/autonomedia/web/main.py

"""Entry point for ``autonomedia``: serve the app and run the scheduler loop.

Binds to loopback by default and holds the single-instance lock while serving.
A non-loopback ``AUTONOMEDIA_HOST`` is refused unless
``AUTONOMEDIA_ALLOW_REMOTE_BIND=1`` (the API has no login). With
``AUTONOMEDIA_SOCKET`` it listens on no port at all, only on a Unix socket in a
private folder: the way to run on a server that other programs share.
"""

import ipaddress
import logging
import os
import stat
import sys
from pathlib import Path

import uvicorn

from autonomedia.core.config import load_settings, settings
from autonomedia.core.instance import AlreadyRunning, instance_lock
from autonomedia.core.logging import configure_logging, runtime_logging
from autonomedia.core.netutil import port_is_free

from .app import app

logger = logging.getLogger("autonomedia.web")


class PortTaken(RuntimeError):
    """Another program listens where the dashboard would."""

    def __init__(self, port: int) -> None:
        super().__init__(
            f"Port {port} is taken by another program; ownwire left it alone. "
            "Write a free port as AUTONOMEDIA_PORT in .env and start again."
        )


def bind_address() -> tuple[str, int]:
    """``AUTONOMEDIA_HOST``/``AUTONOMEDIA_PORT``; ``127.0.0.1:8000`` by default."""
    return settings.host, settings.port


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


#: Files of a shared server's copy belong to its own user alone.
PRIVATE_UMASK = 0o077
OTHERS = stat.S_IRWXG | stat.S_IRWXO


def _private_socket(path: Path) -> str:
    """Make room for the socket; the folder's rights are its only guard.

    The caller holds the instance lock, so a socket found here is a leftover.
    """
    folder = path.parent
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.stat().st_mode & OTHERS:
        sys.stderr.write(
            f"refusing to serve on {path}: other users can open its folder, and "
            f"the API has no login. Run: chmod 700 {folder}\n"
        )
        raise SystemExit(2)
    if path.is_socket():
        path.unlink()
    return str(path)


def main() -> None:
    """``autonomedia``: the dashboard and the scheduler loop in one process."""
    load_settings()
    configure_logging()  # stderr until this process owns the instance
    host, port = bind_address()
    socket = settings.socket_path
    if socket is not None:
        os.umask(PRIVATE_UMASK)
    elif not _is_loopback(host):
        if not settings.allow_remote_bind:
            sys.stderr.write(
                f"refusing to bind to {host}: the API has no login. Use a "
                "loopback AUTONOMEDIA_HOST, or set AUTONOMEDIA_ALLOW_REMOTE_BIND=1 "
                "to serve beyond this machine on purpose.\n"
            )
            raise SystemExit(2)
        logger.warning(
            "binding beyond loopback; the API has no login",
            extra={"host": host, "allowed_hosts": sorted(settings.allowed_hosts)},
        )
    try:
        url = f"unix:{socket}" if socket else f"http://{host}:{port}/"
        with instance_lock(role="app", url=url):
            runtime_logging()  # the lock holder is the log file's only writer
            app.state.run_scheduler = True
            # log_config=None: uvicorn logs through the root JSON handlers
            # (and so into the rotated file) instead of its own prose stderr.
            if socket is not None:
                uvicorn.run(app, uds=_private_socket(socket), log_config=None)
            elif not port_is_free(port, host):
                raise PortTaken(port)
            else:
                uvicorn.run(app, host=host, port=port, log_config=None)
    except (AlreadyRunning, PortTaken) as exc:
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
