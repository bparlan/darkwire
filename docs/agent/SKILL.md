---
name: darkwire
description: Drive the Darkwire social publishing tool from a shell: list ideas, queue and stats, add ideas and generate drafts for the operator to review. Use when the user asks you to plan, draft or check social posts with Darkwire.
---

# Darkwire

Darkwire turns ideas into one draft per platform; the operator approves drafts
and its scheduler publishes them. You draft, the operator approves.

1. Read `docs/AGENT_GUIDE.md` in the Darkwire repository once.
2. List what you can do:
   `uv run autonomedia-ideas actions --json`
3. Run actions, always as the agent, and read the JSON on stdout:
   `uv run autonomedia-ideas do <action> --agent -p key=value`
4. Check `ok`. On `false`, read `error.code` and `error.hint`; exit codes are
   2 invalid, 3 not found, 4 refused, 5 conflict, 1 unexpected.
5. Never approve, connect platforms or change settings (`refused` is
   expected there), never open `runtime/` or `.env` files, never use port
   8000. When drafts are ready, tell the operator to review them in the
   dashboard.

If your client speaks MCP, prefer the server: `claude mcp add darkwire -- uv
run --directory /path/to/darkwire autonomedia-mcp` (see the guide).

To install: copy this folder to your agent's skills directory (for Claude
Code, `~/.claude/skills/darkwire/`) and run commands from the repository root.
