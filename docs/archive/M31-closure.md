# M31 - Closure Record

**Milestone:** M31 - Confidence Spectrum: Earned Auto-Approve
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M31.md`
**Specs:** `docs/specs/M31S1.md`, `docs/specs/M31S2.md`
**Verification:** `docs/verifications/V-M31S1-01.md`, `docs/verifications/V-M31S2-01.md`
**Shipped:** v0.26.0 (M31S1: INC-47..48, commit `f7152e6`), v0.27.0 (M31S2: INC-49..51)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-47 | Band thresholds as settings; scorecard reads them | v0.26.0 |
| INC-48 | Likely-fine review order, approve a Trusted scope, band events job, Review bar | v0.26.0 |
| INC-49 | Schema v16; veto gate in the scheduler view and the publish preflight | v0.27.0 |
| INC-50 | Delegated offer, operator switch, auto-approval with cap and exclusions, automatic demotion | v0.27.0 |
| INC-51 | Confidence actions and routes, rail veto count, recap sample, Review card | v0.27.0 |

## Why the milestone existed

Every draft was reviewed one by one, however good a scope's record. M31 is
Phase 6 of `plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md`: autonomy is earned
per scope from a measured record, a human approves each step up, and demotion
is automatic. It closes that plan.

## Acceptance (results at closure)

- Thresholds are settings; Familiar sorts likely-fine drafts first; Trusted
  approves a scope's passing drafts in one operator click; band changes are
  recorded once (`test_confidence.py`).
- Delegated is offered only on a clean record, switched on only by the
  operator, capped, never for first posts, new links or handles or edited
  ideas; nothing auto-approved posts inside its veto window; every demotion
  trigger switches it off with a reason (`test_delegation.py`).
- Agents and chat can neither approve a scope nor switch auto-approve.
- `just verify` green: 1721 unit + ai, 2 simulation, 19 integration, 47 e2e.

## Caveats carried forward

- No scope is Trusted in the operator's data yet: drafts written before schema
  v15 have no origin, and a scope needs 30 reviews over 14 days, then 14 more
  days, before auto-approve is offered.
- Engagement is judged only with 3 or more posts with numbers in a week;
  below that it neither blocks nor demotes.
- A global halt counts against every delegated scope.

## Artifacts retired

None.
