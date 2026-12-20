"""Typed actions every front end goes through (plan 2026-12-20, M26).

``registry`` holds the machinery (permission classes, origins, validation,
audit); ``catalog`` registers the actions. Import from here.
"""

from autonomedia.actions import catalog as _catalog  # noqa: F401 - registers
from autonomedia.actions.registry import (
    ACTIONS,
    ERROR_CODES,
    ORIGINS,
    Action,
    ActionError,
    Param,
    Permission,
    describe,
    register,
    run,
)

__all__ = [
    "ACTIONS",
    "ERROR_CODES",
    "ORIGINS",
    "Action",
    "ActionError",
    "Param",
    "Permission",
    "describe",
    "register",
    "run",
]
