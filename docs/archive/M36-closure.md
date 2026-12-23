# M36 - Closure Record

**Milestone:** M36 - Review One Idea At A Time
**Closed:** 2026-12-23
**Contract:** `docs/milestones/M36.md`
**Specs:** `docs/specs/M36S1.md`, `docs/specs/M36S2.md`, `docs/specs/M36S3.md`
**Verification:** `docs/verifications/V-M36S1-01.md`, `docs/verifications/V-M36S2-01.md`, `docs/verifications/V-M36S3-01.md`
**Shipped:** v0.36.0 (M36S1: INC-58), v0.37.0 and v0.37.1 (M36S2: INC-59), v0.38.0 (M36S3: INC-60)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-58 | The review screen: one idea, all platforms, one key, undo | v0.36.0 |
| INC-59 | One short and one long text per idea, schema v20; tags only for named accounts | v0.37.0, v0.37.1 |
| INC-60 | One refreshed text before an idea returns, schema v21; 60-day reuse rule | v0.38.0 |

## Caveats carried forward

- The undo list of the Review page is lost on reload.
- The checks do not see a changed meaning or an added sentence; the operator does.
- Two texts of one topic still take turns only by their dates (M38).
- A dropped refresh leaves the platform quiet until a new text is written.

## Artifacts retired

*Approve latest drafts* on the Ideas page. The rewrite reserve is off by
default; its job, setting and reads stay.
