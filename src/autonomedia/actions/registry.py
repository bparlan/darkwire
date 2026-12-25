"""The action registry: typed actions, permission classes and origins.

Every change a front end (the agent CLI today; the MCP server, onboarding cards
and chat later) can make goes through one registered action. An action has a
dotted name, a one-line summary, typed parameters, a permission class and a
function that wraps existing code. :func:`run` checks the caller's origin
against the class, validates and coerces the parameters, calls the function and
records ``action.run`` for anything that is not a read.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Permission(StrEnum):
    """What an action may do; origins are granted a set of these."""

    READ = "read"
    DRAFT = "draft"
    SUGGEST = "suggest"
    CONNECT = "connect"
    APPROVE = "approve"
    SETTINGS = "settings"
    #: The Brand Ledger: a handle there widens the mention fence auto-approve
    #: trusts, so it is the operator's alone (audit v3.0 C3).
    BRANDS = "brands"
    #: Notes: what the operator wrote for nobody else (M41). Reading them is
    #: not ``read``, which agents have.
    PRIVATE = "private"
    #: Articles (M43): agents may draft them and read those opened to them. Not
    #: ``read`` or ``draft``, which Chat has: Chat sends what it reads to a model.
    ARTICLES = "articles"


#: Who may run what. ``agent`` covers any AI caller: it may read, draft and
#: suggest; approving, connecting, settings and brands stay with the operator.
#: ``chat`` runs only what the operator confirmed in the chat panel.
ORIGINS: dict[str, frozenset[Permission]] = {
    "operator": frozenset(Permission),
    "agent": frozenset(
        {
            Permission.READ,
            Permission.DRAFT,
            Permission.SUGGEST,
            Permission.ARTICLES,
        }
    ),
    # A chat proposal the operator confirmed (M30): it may change settings
    # (not the operator-only ones), never approve a draft, connect a platform
    # or edit the Brand Ledger.
    "chat": frozenset(
        {Permission.READ, Permission.DRAFT, Permission.SUGGEST, Permission.SETTINGS}
    ),
}

#: Parameter kinds and what a value must be after coercion.
KINDS = ("str", "int", "float", "bool", "list[str]")

#: Error codes an action can answer with (and the CLI's exit codes for them).
ERROR_CODES = ("invalid", "refused", "not_found", "conflict")

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class ActionError(Exception):
    """An action refused its input or its caller; nothing was changed."""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unknown action error code {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def as_dict(self) -> dict[str, str]:
        """The error as the CLI's JSON ``error`` object."""
        return {"code": self.code, "message": self.message, "hint": self.hint}


@dataclass(frozen=True)
class Param:
    """One typed parameter of an action."""

    name: str
    kind: str
    help: str
    required: bool = False
    default: Any = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"{self.name}: unknown parameter kind {self.kind!r}")

    def describe(self) -> dict[str, Any]:
        """The parameter as listed by ``actions --json``."""
        return {
            "name": self.name,
            "kind": self.kind,
            "required": self.required,
            "default": self.default,
            "help": self.help,
        }


@dataclass(frozen=True)
class Action:
    """One registered action."""

    name: str
    summary: str
    cls: Permission
    fn: Callable[..., Any]
    params: tuple[Param, ...] = field(default_factory=tuple)
    #: It changes nothing, though its class also holds actions that do.
    only_reads: bool = False

    @property
    def is_read(self) -> bool:
        """Whether it changes nothing."""
        return self.only_reads or self.cls is Permission.READ

    def describe(self) -> dict[str, Any]:
        """The action as listed by ``actions --json``."""
        return {
            "name": self.name,
            "summary": self.summary,
            "class": self.cls.value,
            "params": [param.describe() for param in self.params],
        }


ACTIONS: dict[str, Action] = {}


def register(action: Action) -> Action:
    """Add an action; a second action with the same name is a bug."""
    if action.name in ACTIONS:
        raise ValueError(f"action {action.name!r} is registered twice")
    ACTIONS[action.name] = action
    return action


def describe() -> list[dict[str, Any]]:
    """Every action, sorted by name, as listed by ``actions --json``."""
    return [ACTIONS[name].describe() for name in sorted(ACTIONS)]


def _coerce(param: Param, value: Any) -> Any:
    def bad(expected: str) -> ActionError:
        return ActionError(
            "invalid", f"{param.name} must be {expected}, got {value!r}", param.help
        )

    if param.kind == "str":
        if isinstance(value, str):
            return value
        if isinstance(value, int | float) and not isinstance(value, bool):
            return str(value)
        raise bad("text")
    if param.kind == "bool":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        raise bad("true or false")
    if param.kind == "int":
        if isinstance(value, bool):
            raise bad("a whole number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise bad("a whole number") from None
        if not number.is_integer():
            raise bad("a whole number")
        return int(number)
    if param.kind == "float":
        if isinstance(value, bool):
            raise bad("a number")
        try:
            return float(value)
        except (TypeError, ValueError):
            raise bad("a number") from None
    # list[str]: a list, a JSON list in text, or comma-separated text.
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                value = json.loads(text)
            except ValueError:
                raise bad("a list of text") from None
        else:
            value = [part.strip() for part in text.split(",") if part.strip()]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise bad("a list of text")
    return value


def _validate(action: Action, params: dict[str, Any]) -> dict[str, Any]:
    known = {param.name: param for param in action.params}
    unknown = sorted(set(params) - set(known))
    if unknown:
        raise ActionError(
            "invalid",
            f"{action.name} has no parameter {', '.join(unknown)}",
            "run `autonomedia-ideas actions --json` to list its parameters",
        )
    coerced: dict[str, Any] = {}
    for name, param in known.items():
        if name in params and params[name] is not None:
            coerced[name] = _coerce(param, params[name])
        elif param.required:
            raise ActionError("invalid", f"{action.name} needs {name}", param.help)
        elif param.default is not None:
            coerced[name] = param.default
    return coerced


def validate(name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Check ``params`` for action ``name`` without running it (M30 proposals).

    Returns:
        The coerced parameters.

    Raises:
        ActionError: unknown action, or invalid parameters.
    """
    action = ACTIONS.get(name)
    if action is None:
        raise ActionError("invalid", f"no action named {name!r}")
    return _validate(action, params)


def _record_refused(name: str, origin: str, params: dict[str, Any], by: str) -> None:
    """Leave a trace of a refused attempt (audit v3.0 C8): names, never values."""
    from autonomedia.core import events  # local: events imports database

    events.record(
        "action.refused", action=name, origin=origin, params=sorted(params), by=by
    )


def run(name: str, params: dict[str, Any] | None = None, *, origin: str) -> Any:
    """Run one action for ``origin`` and return its JSON-serializable result.

    Raises:
        ActionError: unknown action, refused origin, invalid parameters, or an
            error the action itself reports (``not_found``, ``conflict``).
    """
    action = ACTIONS.get(name)
    if action is None:
        raise ActionError(
            "invalid",
            f"no action named {name!r}",
            "run `autonomedia-ideas actions` to list them",
        )
    granted = ORIGINS.get(origin)
    if granted is None:
        raise ValueError(f"unknown origin {origin!r}")
    if action.cls not in granted:
        _record_refused(name, origin, params or {}, "class")
        raise ActionError(
            "refused",
            f"{name} needs the {action.cls.value} permission, which the {origin} "
            "origin does not have",
            "the operator runs it, from the dashboard or without --agent",
        )
    coerced = _validate(action, params or {})
    from autonomedia.core import origin as work_origin  # local: keep imports light

    # Drafts written by this action record who asked for them (M29S2).
    try:
        with work_origin.acting_as(origin):
            if inspect.iscoroutinefunction(action.fn):
                result = asyncio.run(action.fn(**coerced))
            else:
                result = action.fn(**coerced)
    except ActionError as exc:
        if exc.code == "refused":  # the action itself refused this origin
            _record_refused(name, origin, coerced, "action")
        raise
    if not action.is_read:
        from autonomedia.core import events  # local: events imports database

        events.record("action.run", action=name, origin=origin, params=sorted(coerced))
    # Plain JSON for every front end: datetimes and other objects become text.
    return json.loads(json.dumps(result, default=str))


__all__ = [
    "ACTIONS",
    "ERROR_CODES",
    "KINDS",
    "ORIGINS",
    "Action",
    "ActionError",
    "Param",
    "Permission",
    "describe",
    "register",
    "run",
    "validate",
]
