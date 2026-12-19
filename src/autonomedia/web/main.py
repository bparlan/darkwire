# src/autonomedia/web/main.py

"""Entry point for ``autonomedia``: serve the app and run the scheduler loop.

Binds to loopback by default and holds the single-instance lock while serving.
A non-loopback ``AUTONOMEDIA_HOST`` is refused unless
``AUTONOMEDIA_ALLOW_REMOTE_BIND=1`` (the API has no login).
"""

import ipaddress
import logging
import sys

import uvicorn

from autonomedia.core.config import load_settings, settings
from autonomedia.core.instance import AlreadyRunning, instance_lock
from autonomedia.core.logging import configure_logging, runtime_logging

from .app import app

logger = logging.getLogger("autonomedia.web")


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


def main() -> None:
    """``autonomedia``: the dashboard and the scheduler loop in one process."""
    load_settings()
    configure_logging()  # stderr until this process owns the instance
    host, port = bind_address()
    if not _is_loopback(host):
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
        with instance_lock(role="app", url=f"http://{host}:{port}/"):
            runtime_logging()  # the lock holder is the log file's only writer
            app.state.run_scheduler = True
            # log_config=None: uvicorn logs through the root JSON handlers
            # (and so into the rotated file) instead of its own prose stderr.
            uvicorn.run(app, host=host, port=port, log_config=None)
    except AlreadyRunning as exc:
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
