"""Agent commands: ``actions`` lists the action registry, ``do`` runs one action.

``do`` never prompts and prints exactly one JSON document on stdout, so an agent
with a shell can drive ownwire (see ``docs/AGENT_GUIDE.md``). Logs go to
stderr. Exit codes follow ``EXIT_CODES``.
"""

import argparse
import json
import os
import sys
from typing import Any

from autonomedia.cli.commands.parsing import Subparsers

#: Exit code per action error code; anything unexpected exits 1 as ``error``.
EXIT_CODES = {"invalid": 2, "not_found": 3, "refused": 4, "conflict": 5}
UNEXPECTED_EXIT = 1

#: ``AUTONOMEDIA_AGENT`` set to one of these runs ``do`` as the agent origin.
AGENT_ENV = "AUTONOMEDIA_AGENT"
_TRUE_WORDS = {"1", "true", "yes", "on"}


def _origin(args: argparse.Namespace) -> str:
    if args.agent or os.getenv(AGENT_ENV, "").strip().lower() in _TRUE_WORDS:
        return "agent"
    return "operator"


def _value(text: str) -> Any:
    """A ``-p`` value: JSON when it parses (numbers, lists, true), else text."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def _params(args: argparse.Namespace) -> dict[str, Any]:
    from autonomedia.actions import ActionError

    params: dict[str, Any] = {}
    for pair in args.param or []:
        key, sep, raw = pair.partition("=")
        if not sep or not key.strip():
            raise ActionError("invalid", f"-p needs key=value, got {pair!r}")
        params[key.strip()] = _value(raw)
    if args.input:
        try:
            given = json.loads(args.input)
        except ValueError as exc:
            raise ActionError("invalid", f"--input is not JSON: {exc}") from None
        if not isinstance(given, dict):
            raise ActionError("invalid", "--input must be a JSON object")
        params.update(given)
    return params


def unexpected(exc: Exception) -> dict[str, Any]:
    """The answer for what no code foresaw."""
    return {
        "ok": False,
        "error": {
            "code": "error",
            "message": f"{type(exc).__name__}: {exc}",
            "hint": "see the log on stderr",
        },
    }


def emit(document: dict[str, Any]) -> None:
    """Print one JSON document on stdout."""
    sys.stdout.write(json.dumps(document, indent=2, default=str) + "\n")
    sys.stdout.flush()


def cmd_do(args: argparse.Namespace) -> None:
    """Run one action and print its JSON envelope; exit with its error class."""
    from autonomedia import actions
    from autonomedia.core.database import init_db

    try:
        init_db()
        result = actions.run(args.action, _params(args), origin=_origin(args))
    except actions.ActionError as exc:
        emit({"ok": False, "error": exc.as_dict()})
        raise SystemExit(EXIT_CODES[exc.code]) from None
    except Exception as exc:  # noqa: BLE001 - one JSON answer, whatever happened
        emit(unexpected(exc))
        raise SystemExit(UNEXPECTED_EXIT) from None
    emit({"ok": True, "action": args.action, "result": result})


def cmd_actions(args: argparse.Namespace) -> None:
    """List every action: name, class and summary (``--json``: with params)."""
    from autonomedia import actions

    listed = actions.describe()
    if args.json:
        emit({"actions": listed, "origins": _origins()})
        return
    for item in listed:
        print(f"  {item['name']:<18}{item['class']:<10}{item['summary']}")


def _origins() -> dict[str, list[str]]:
    from autonomedia.actions import ORIGINS

    return {name: sorted(p.value for p in granted) for name, granted in ORIGINS.items()}


def add_actions(subparsers: Subparsers) -> None:
    """Register ``actions``."""
    parser = subparsers.add_parser(
        "actions", help="List the actions agents and front ends can run"
    )
    parser.add_argument(
        "--json", action="store_true", help="Print the registry as JSON"
    )
    parser.set_defaults(func=cmd_actions)


def add_do(subparsers: Subparsers) -> None:
    """Register ``do``."""
    parser = subparsers.add_parser(
        "do", help="Run one action and print JSON (for agents; never prompts)"
    )
    parser.add_argument("action", help="the action's name, for example ideas.list")
    parser.add_argument(
        "-p",
        "--param",
        action="append",
        metavar="KEY=VALUE",
        help="a parameter (value parsed as JSON when it parses); repeatable",
    )
    parser.add_argument("--input", help="parameters as one JSON object")
    parser.add_argument(
        "--agent",
        action="store_true",
        help=f"run as the agent origin (also: {AGENT_ENV}=1)",
    )
    parser.set_defaults(func=cmd_do)
