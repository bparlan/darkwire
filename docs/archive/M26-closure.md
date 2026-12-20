# M26 - Closure Record

**Milestone:** M26 - Action Layer, JSON CLI and Agent Guide
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M26.md`
**Spec:** `docs/specs/M26S1.md`
**Verification:** `docs/verifications/V-M26S1-01.md`
**Shipped:** v0.18.0 (`INC-25`, `INC-26`, `INC-27`; commit `2cfed89`)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-25 | `actions/`: registry, permission classes, origins, `action.run`, first 15 actions | v0.18.0, ledger `INC-25` |
| INC-26 | CLI `actions` and `do`: JSON envelope, error and exit codes, agent origin | v0.18.0, ledger `INC-26` |
| INC-27 | `docs/AGENT_GUIDE.md`, `docs/agent/SKILL.md`, guide contract test | v0.18.0, ledger `INC-27` |

## Why the milestone existed

Agents could only drive Darkwire by scraping human CLI output, and the CLI had
no way to list or create ideas or drafts. Nothing said in one place what may
change state or who asked. M26 is Phase 1 of the agents and onboarding plan
(`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md`): one action layer every
later front end (MCP, connect flow, cards, chat) reuses.

## Acceptance (M26.md items, results at closure)

| # | Result |
|---|---|
| 1 | `actions --json` lists 15 actions with name, summary, class and parameters; `test_every_action_is_described_completely` passes. |
| 2 | An agent with `--agent` lists, creates and drafts ideas, lists drafts and reads queue, stats and alerts (`test_actions.py`, `test_actions_cli.py`). |
| 3 | `drafts.approve`, `drafts.reject` and `settings.set` are refused to the agent origin with `refused`, exit 4, and change nothing. |
| 4 | Invalid input answers `invalid` / exit 2; an unknown id `not_found` / exit 3. |
| 5 | Non-read actions record `action.run` with origin; reads record nothing. |
| 6 | The guide names every action and error code (`test_agent_guide.py`). |
| 7 | `just verify` green: 1443 unit + ai, 2 simulation, 19 integration, 43 e2e. |

## Caveats carried forward

- In a shell, the agent origin is honesty, not enforcement: an agent that
  leaves out `--agent` runs as the operator. M27's MCP server enforces it.
- The `suggest` and `connect` classes exist but have no actions yet (M28, M29).
- v0.18.0 also releases everything under `[Unreleased]` since 0.17.0 (new
  platforms, both audits' fixes, the refactor).

## Artifacts retired

None.
