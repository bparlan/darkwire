"""``setup``, ``start``, ``stop`` and ``status``: this copy, without a dashboard.

Each prints exactly one JSON document, with ``ok`` first, and exits like ``do``
(``EXIT_CODES``). They are for the person or the agent that sets ownwire up.
"""

import argparse
import logging
from collections.abc import Callable
from typing import Any

from autonomedia.cli.commands.actions import (
    EXIT_CODES,
    UNEXPECTED_EXIT,
    emit,
    unexpected,
)
from autonomedia.cli.commands.parsing import Subparsers


def _answer(work: Callable[[], dict[str, Any]]) -> None:
    from autonomedia.core.logging import configure_logging
    from autonomedia.service import ServiceError

    configure_logging(stream_level=logging.WARNING)
    try:
        result = work()
    except ServiceError as exc:
        emit({"ok": False, "error": exc.as_dict()})
        raise SystemExit(EXIT_CODES[exc.code]) from None
    except Exception as exc:  # noqa: BLE001 - one JSON answer, whatever happened
        emit(unexpected(exc))
        raise SystemExit(UNEXPECTED_EXIT) from None
    emit({"ok": True, **result})


def cmd_setup(args: argparse.Namespace) -> None:
    """Make ``.env`` and the database; keep both when they exist."""
    from autonomedia import service

    _answer(service.setup)


def cmd_start(args: argparse.Namespace) -> None:
    """Start in the background; answer once the dashboard answers."""
    from autonomedia import service

    _answer(service.start)


def cmd_stop(args: argparse.Namespace) -> None:
    """End what ``start`` started, and nothing else."""
    from autonomedia import service

    _answer(service.stop)


def cmd_status(args: argparse.Namespace) -> None:
    """Say whether this copy runs, and where."""
    from autonomedia import service

    _answer(service.status)


def add_setup(subparsers: Subparsers) -> None:
    """Register ``setup``."""
    parser = subparsers.add_parser(
        "setup", help="Set a fresh copy up: .env with a free port, and the database"
    )
    parser.set_defaults(func=cmd_setup)


def add_start(subparsers: Subparsers) -> None:
    """Register ``start``."""
    parser = subparsers.add_parser(
        "start", help="Start the dashboard and the scheduler in the background"
    )
    parser.set_defaults(func=cmd_start)


def add_stop(subparsers: Subparsers) -> None:
    """Register ``stop``."""
    parser = subparsers.add_parser("stop", help="End what start started")
    parser.set_defaults(func=cmd_stop)


def add_status(subparsers: Subparsers) -> None:
    """Register ``status``."""
    parser = subparsers.add_parser("status", help="Whether this copy runs, and where")
    parser.set_defaults(func=cmd_status)
