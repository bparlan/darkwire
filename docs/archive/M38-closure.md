# M38 - Closure Record

**Milestone:** M38 - Campaigns And Library
**Closed:** 2026-12-23
**Contract:** `docs/milestones/M38.md`
**Specs:** `docs/specs/M38S1.md`, `docs/specs/M38S2.md`
**Verification:** `docs/verifications/V-M38S1-01.md`, `docs/verifications/V-M38S2-01.md`
**Shipped:** v0.41.0 (M38S1: INC-63), v0.42.0 (M38S2: INC-64)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-63 | Campaigns: join and leave, texts take turns, a topic spreads over days | v0.41.0 |
| INC-64 | Library: one row and one page per campaign, bulk change with undo | v0.42.0 |

## Caveats carried forward

- The list reads the newest 500 ideas and filters them in the browser.
- A campaign keeps the name of its first idea; it cannot be renamed yet.
- The Brand Ledger lists a brand's ideas, not its campaigns.
- Only the last bulk change can be undone.

## Artifacts retired

The detail row inside the Ideas table, the batch filter (the search finds a
batch), *Apply filters* and *Refresh Ideas*.
