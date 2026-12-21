"""``autonomedia-mcp``: a local stdio MCP server over the action registry (M27).

An MCP client (Claude Code, ohmypi, ...) starts this on the operator's machine
and talks to it over stdin/stdout; there is no network listener. Tools are
generated from ``autonomedia.actions``: one per action the ``agent`` origin may
run. Every call runs as the agent, so approving, connecting and settings stay
with the operator however the client asks. Logs go to stderr.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import anyio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from autonomedia import __version__, actions
from autonomedia.actions import ActionError, Permission

logger = logging.getLogger("autonomedia.mcp")

ORIGIN = "agent"
SERVER_NAME = "darkwire"

#: JSON Schema type per action parameter kind.
SCHEMA_TYPES: dict[str, dict[str, Any]] = {
    "str": {"type": "string"},
    "int": {"type": "integer"},
    "float": {"type": "number"},
    "bool": {"type": "boolean"},
    "list[str]": {"type": "array", "items": {"type": "string"}},
}

INSTRUCTIONS = (
    "Darkwire turns ideas into one draft per social platform; the operator "
    "approves drafts and its scheduler publishes them. You may read, add ideas "
    "and generate drafts. You cannot approve, connect platforms or change "
    "settings: tell the operator when drafts are ready for review in the "
    "dashboard (http://127.0.0.1:8000, Review). Every tool answers "
    '{"ok": true, "action", "result"} or {"ok": false, "error": {"code", '
    '"message", "hint"}}.'
)


def tool_name(action_name: str) -> str:
    """The MCP tool name for an action (``ideas.list`` -> ``ideas_list``)."""
    return action_name.replace(".", "_")


def _granted() -> dict[str, actions.Action]:
    allowed = actions.ORIGINS[ORIGIN]
    return {
        tool_name(name): action
        for name, action in sorted(actions.ACTIONS.items())
        if action.cls in allowed
    }


def _schema(action: actions.Action) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for param in action.params:
        prop = {**SCHEMA_TYPES[param.kind], "description": param.help}
        if param.default is not None:
            prop["default"] = param.default
        properties[param.name] = prop
    return {
        "type": "object",
        "properties": properties,
        "required": [param.name for param in action.params if param.required],
        "additionalProperties": False,
    }


def tools() -> list[types.Tool]:
    """One tool per action the agent origin may run."""
    return [
        types.Tool(
            name=name,
            description=f"{action.summary} ({action.cls.value})",
            input_schema=_schema(action),
            annotations=types.ToolAnnotations(
                read_only_hint=action.cls is Permission.READ
            ),
        )
        for name, action in _granted().items()
    ]


def _run(action_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Sync: run one action as the agent and build the ``do`` envelope."""
    from autonomedia.core.database import init_db

    try:
        init_db()
        result = actions.run(action_name, arguments, origin=ORIGIN)
    except ActionError as exc:
        return {"ok": False, "error": exc.as_dict()}
    except Exception as exc:  # noqa: BLE001 - one envelope, whatever happened
        # The same answer as ``do`` (cli/commands/actions.py); details on stderr.
        logger.exception("action failed", extra={"action": action_name})
        return {
            "ok": False,
            "error": {
                "code": "error",
                "message": f"{type(exc).__name__}: {exc}",
                "hint": "see the server log on stderr",
            },
        }
    return {"ok": True, "action": action_name, "result": result}


async def call(name: str, arguments: dict[str, Any] | None) -> types.CallToolResult:
    """Run the tool ``name`` and return the envelope as text and structure."""
    by_tool = {tool_name(action_name): a for action_name, a in actions.ACTIONS.items()}
    action = by_tool.get(name)
    if action is None:
        envelope: dict[str, Any] = {
            "ok": False,
            "error": ActionError(
                "invalid", f"no tool named {name!r}", "list the tools again"
            ).as_dict(),
        }
    else:
        # The registry refuses operator-only actions for the agent origin.
        # SQLite runs in a worker thread, never on the event loop.
        envelope = await asyncio.to_thread(_run, action.name, dict(arguments or {}))
    return types.CallToolResult(
        content=[
            types.TextContent(type="text", text=json.dumps(envelope, default=str))
        ],
        structured_content=envelope,
        is_error=not envelope["ok"],
    )


def build_server() -> Server[Any]:
    """The ``darkwire`` MCP server with tools from the action registry."""

    async def on_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools())

    async def on_call_tool(
        _ctx: Any, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        return await call(params.name, params.arguments)

    return Server(
        SERVER_NAME,
        version=__version__,
        instructions=INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def serve() -> None:
    """Serve one MCP connection over stdin/stdout until the client closes it."""
    server = build_server()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream, write_stream, server.create_initialization_options()
        )


def main() -> None:
    """Entry point of ``autonomedia-mcp``: settings, stderr logging, stdio."""
    from autonomedia.core.config import load_settings
    from autonomedia.core.logging import configure_logging

    load_settings()
    configure_logging()  # stderr: stdout carries MCP messages only
    anyio.run(serve)


if __name__ == "__main__":
    main()
