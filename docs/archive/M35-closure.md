# M35 - Closure Record

**Milestone:** M35 - Frequency Where You Write
**Closed:** 2026-12-22
**Contract:** `docs/milestones/M35.md`
**Spec:** `docs/specs/M35S1.md`
**Verification:** `docs/verifications/V-M35S1-01.md`
**Shipped:** v0.35.0 (M35S1: INC-57)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-57 | Schema v19 categories, follow or own frequency, fit and proposal, full Edit form, Categories card | v0.35.0 |

## Caveats carried forward

- Two texts of one topic still take turns only by their dates (M38).
- A follower's rhythm is a copy on the idea's row; a direct SQL edit of a
  category would not reach it. `update_category` is the only writer.
- A paused idea with its own weekly frequency resumes weekly.

## Artifacts retired

The Interval policy card and the *Make recurring* button; their routes stay.
