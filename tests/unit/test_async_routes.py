"""P0.5: async routes never block the event loop the scheduler shares.

Since one process runs the dashboard and the scheduler (P0.3), a synchronous
database or filesystem call inside an ``async def`` route stalls the scheduler
too. Such a route must ``await`` an ``async_*`` wrapper, use
``asyncio.to_thread``, or be a plain ``def`` (FastAPI runs those in a thread).

This test reads every router and fails on an un-awaited call to a synchronous
``autonomedia`` function, unless the function is on the short list of pure,
in-memory helpers below. Add to that list only with a reason.
"""

from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path

ROUTERS = Path(__file__).resolve().parents[2] / "src/autonomedia/web/routers"

# Pure or near-pure: text/length math, path joining, one small file stat.
CHEAP = {
    "decorate_draft": "length budget and brand warnings over an in-memory string",
    "connection_status": "one stat and a small JSON read of session.json",
    "project_path": "path joining",
    "select_next": "picks one row from an already-built schedule view",
    "apply_states": "content_state() over rows, given already-read eligible ids",
    "filter_state": "keeps the rows in one state from an in-memory list",
    "require_platform": "a membership test against an in-memory set of names",
    "note_errors": "turns a refused note into an HTTP answer; no I/O",
    "idea_targets": "json.loads of an idea's in-memory platforms column",
}


def _blocking_calls() -> list[str]:
    found = []
    for path in sorted(ROUTERS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        sync_imports = set()
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "autonomedia"
            ):
                module = importlib.import_module(node.module)
                for alias in node.names:
                    obj = getattr(module, alias.name, None)
                    if (
                        callable(obj)
                        and not inspect.isclass(obj)
                        and not inspect.iscoroutinefunction(obj)
                    ):
                        sync_imports.add(alias.asname or alias.name)
        for node in tree.body:
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            awaited = {id(n.value) for n in ast.walk(node) if isinstance(n, ast.Await)}
            for call in ast.walk(node):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id in sync_imports
                    and call.func.id not in CHEAP
                    and id(call) not in awaited
                ):
                    found.append(
                        f"{path.name}:{call.lineno} {node.name} -> {call.func.id}"
                    )
    return found


def test_async_routes_do_not_call_blocking_helpers():
    assert _blocking_calls() == []
