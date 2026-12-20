# M27 - Closure Record

**Milestone:** M27 - Local MCP Server
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M27.md`
**Spec:** `docs/specs/M27S1.md`
**Verification:** `docs/verifications/V-M27S1-01.md`
**Shipped:** v0.19.0 (`INC-28`, `INC-29`; commit `297aa70`)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-28 | `autonomedia-mcp`: tools from the action registry, agent origin, envelope, stdio | v0.19.0, ledger `INC-28` |
| INC-29 | Guide section and client setup; in-process and stdio MCP tests | v0.19.0, ledger `INC-29` |

## Why the milestone existed

M26's JSON CLI trusts a shell agent to pass `--agent`. MCP clients discover
and call tools natively, and a server can enforce the agent origin. M27 is
Phase 2 of `plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md`.

## Acceptance (M27.md items, results at closure)

| # | Result |
|---|---|
| 1 | The tool list equals the agent-permitted actions; schemas match parameters (`test_the_tools_are_exactly_the_agent_permitted_actions`). |
| 2 | Create → generate → list over MCP; `action.run` origin `agent`. |
| 3 | `drafts_approve` by name answers `refused`; the draft stays unapproved. |
| 4 | Unknown tool, missing or mistyped arguments answer `invalid`. |
| 5 | A real stdio subprocess lists tools and answers; stdout carries MCP only. |
| 6 | `docs/AGENT_GUIDE.md` has the Claude Code command and a generic `mcpServers` config. |
| 7 | `just verify` green. |

## Caveats carried forward

- The server uses the operator's database and settings directly; it does not
  need the app running. Publishing still needs operator approval.
- The `suggest` class has no actions yet (M29 adds suggestion cards).

## Artifacts retired

None.
