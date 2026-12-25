"""M27: the local MCP server, driven by the SDK's in-process client."""

from __future__ import annotations

import pytest
from mcp import Client

from autonomedia import actions
from autonomedia.core import events
from autonomedia.core.database import (
    close_connection,
    get_contents,
    init_db,
    save_content,
    store_idea,
)
from autonomedia.mcp_server import server as mcp_server


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "mcp.db"))
    monkeypatch.setenv("AUTONOMEDIA_LLM", "off")
    init_db()
    try:
        yield
    finally:
        close_connection()


async def _call(name: str, arguments: dict | None = None):
    async with Client(mcp_server.build_server()) as client:
        return await client.call_tool(name, arguments or {})


async def test_the_tools_are_exactly_the_agent_permitted_actions(db):
    async with Client(mcp_server.build_server()) as client:
        listed = (await client.list_tools()).tools

    allowed = actions.ORIGINS["agent"]
    expected = sorted(
        mcp_server.tool_name(name)
        for name, action in actions.ACTIONS.items()
        if action.cls in allowed
    )
    assert sorted(tool.name for tool in listed) == expected
    assert "drafts_approve" not in expected and "settings_set" not in expected

    by_name = {tool.name: tool for tool in listed}
    for name, action in actions.ACTIONS.items():
        tool = by_name.get(mcp_server.tool_name(name))
        if tool is None:
            continue
        schema = tool.input_schema
        assert set(schema["properties"]) == {p.name for p in action.params}
        assert schema["required"] == [p.name for p in action.params if p.required]
        assert schema["additionalProperties"] is False
        reads = action.cls.value == "read" or name in (
            "articles.list",
            "articles.get",
            "articles.check",
        )
        assert tool.annotations.read_only_hint is reads


async def test_an_agent_creates_drafts_and_lists_them(db):
    created = await _call(
        "ideas_create",
        {"topic": "Launch", "content": "We launch today.", "platforms": ["mastodon"]},
    )
    assert not created.is_error
    idea_id = created.structured_content["result"]["idea"]["id"]

    generated = await _call("drafts_generate", {"idea_ids": [idea_id]})
    assert generated.structured_content["result"]["report"]["created"] == 1

    listed = await _call("drafts_list", {"idea_id": idea_id})
    assert listed.structured_content["result"]["count"] == 1
    origins = {e["data"]["origin"] for e in events.recent(10, kinds=["action.run"])}
    assert origins == {"agent"}


async def test_an_operator_only_action_is_refused_by_name(db):
    idea_id = store_idea("t", "c", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft.")["id"]

    answer = await _call("drafts_approve", {"content_id": content_id})

    assert answer.is_error
    assert answer.structured_content["error"]["code"] == "refused"
    assert get_contents(idea_id)[0]["approved_at"] is None


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("no_such_tool", {}),
        ("ideas_get", {}),
        ("ideas_list", {"limit": "many"}),
    ],
)
async def test_invalid_calls_answer_invalid(db, name, arguments):
    answer = await _call(name, arguments)
    assert answer.is_error
    assert answer.structured_content["error"]["code"] == "invalid"


async def test_an_unexpected_exception_keeps_the_envelope(db, monkeypatch):
    """Audit v3.0 D7: a crash answers ``ok: false`` with ``code: error``."""

    def boom(*_args, **_kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(mcp_server.actions, "run", boom)
    answer = await _call("queue_show")

    assert answer.is_error
    error = answer.structured_content["error"]
    assert answer.structured_content["ok"] is False
    assert error["code"] == "error"
    assert "RuntimeError: disk on fire" in error["message"]


async def test_the_answer_is_also_json_text(db):
    import json

    answer = await _call("queue_show")
    assert json.loads(answer.content[0].text) == answer.structured_content


def test_the_stdio_server_writes_only_mcp_messages_to_stdout(tmp_path):
    """Start ``autonomedia-mcp`` as a subprocess and talk to it over stdio."""
    import asyncio
    import os
    import sys

    from mcp import StdioServerParameters

    from autonomedia.core.config.settings import documented_names

    # The server loads the env files: every documented name is set empty so
    # neither the project's nor the home .env can fill one in, and no secret
    # of the shell reaches it.
    secret = ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "SIGNER")
    env = {
        name: value
        for name, value in os.environ.items()
        if not any(marker in name for marker in secret)
    }
    env.update(dict.fromkeys(documented_names(), ""))
    env.update(
        {
            "AUTONOMEDIA_DB_PATH": str(tmp_path / "stdio.db"),
            "AUTONOMEDIA_LLM": "off",
            "AUTONOMEDIA_HOME_ENV": "/nonexistent/darkwire-mcp-test.env",
            "BROWSER_DATA_DIR": str(tmp_path / "profiles"),
        }
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "autonomedia.mcp_server.server"],
        env=env,
    )

    async def run():
        async with Client(params) as client:
            names = [tool.name for tool in (await client.list_tools()).tools]
            answer = await client.call_tool("ideas_list", {})
            return names, answer

    names, answer = asyncio.run(run())
    assert "ideas_list" in names
    assert answer.structured_content["ok"] is True
