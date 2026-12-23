# M39 - Closure Record

**Milestone:** M39 - Quick Box, Command Box, Chat Drawer
**Closed:** 2026-12-23
**Contract:** `docs/milestones/M39.md`
**Specs:** `docs/specs/M39S1.md`, `docs/specs/M39S2.md`
**Verification:** `docs/verifications/V-M39S1-01.md`, `docs/verifications/V-M39S2-01.md`
**Shipped:** v0.43.0 (M39S1: INC-65), v0.44.0 (M39S2: INC-66)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-65 | Quick box: one text read by code, drafts written in the background | v0.43.0 |
| INC-66 | Command box; Chat as a drawer beside any page | v0.44.0 |

## Caveats carried forward

- The box offers everyday commands, not every registered action: the CLI and MCP
  server have all of them.
- It searches the newest 500 ideas, like the Library.
- Chat does not know which page is open beside it.

## Artifacts retired

The Chat tab on Today and its page (`#chat` opens the drawer).
