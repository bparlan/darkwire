# M37 - Closure Record

**Milestone:** M37 - Five Pages And Today
**Closed:** 2026-12-23
**Contract:** `docs/milestones/M37.md`
**Specs:** `docs/specs/M37S1.md`, `docs/specs/M37S2.md`
**Verification:** `docs/verifications/V-M37S1-01.md`, `docs/verifications/V-M37S2-01.md`
**Shipped:** v0.39.0 (M37S1: INC-61), v0.40.0 (M37S2: INC-62)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-61 | Five pages with tabs and addresses, Today, the left panel | v0.39.0 |
| INC-62 | One mode switch on Today, undo notes, pause a next post | v0.40.0 |

## Caveats carried forward

- The pages behind the tabs keep their old names and layout until M38 and M40.
- An undo note keeps the last action only and is lost on reload.
- Moving a next post to another time comes with the Calendar (M40).

## Artifacts retired

The counts, *Last activity* and *Problems in 24 h* of the left panel (their data
stays in `GET /api/rail`), the mode switches on Scheduler and Settings.
