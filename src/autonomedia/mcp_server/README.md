# `mcp_server/`

`autonomedia-mcp`: a local MCP server over stdio (M27). An MCP client (Claude
Code, ohmypi, ...) starts it on the operator's machine; it opens no network
port.

| Module | Holds |
|---|---|
| `server.py` | `build_server`, `tools` (generated from `autonomedia.actions`), `call`, `serve`, `main` |

- One tool per action the `agent` origin may run (`read`, `draft`,
  `suggest`); name = action name with `_` for `.`; schema from the action's
  parameters; `readOnlyHint` for reads.
- Every call runs as the agent in a worker thread and answers the CLI `do`
  envelope as text and structured content; failures are error results.
- Adding a tool means adding an action in `actions/catalog.py`; nothing here
  changes. Client setup: `docs/AGENT_GUIDE.md`.
