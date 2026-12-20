# M30 - Closure Record

**Milestone:** M30 - Chat Panel
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M30.md`
**Specs:** `docs/specs/M30S1.md`
**Verification:** `docs/verifications/V-M30S1-01.md`
**Shipped:** v0.25.0 (M30S1: INC-45..46)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-45 | `chat` origin, proposal cards apart from rule cards, `registry.validate` | v0.25.0 |
| INC-46 | Conversation (reads by code, JSON protocol, proposal checks), `/api/chat`, Chat view | v0.25.0 |

## Why the milestone existed

Questions about Darkwire's state needed several pages, and turning a request
into a change meant finding the right control. M30 is Phase 5 of
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md`, built on the AI policy
amendment: AI may propose operator actions; code executes them only after the
operator confirms.

## Acceptance (results at closure)

- Answers come from read actions the code ran for the model (`test_chat.py`).
- Proposals are checked; unknown actions, invalid input, approve and connect
  are dropped with a reason (`test_chat.py`).
- Confirming runs the action as origin `chat`, recorded in `action.run` and on
  drafts (`test_chat.py`, `test_chat_api.py`).
- Chat proposals and rule cards never remove each other (`test_chat.py`).
- AI off: the view is hidden and `/api/chat` answers 503
  (`test_chat_api.py`, `test_chat_view.py`).
- `just verify` green: 1696 unit + ai, 2 simulation, 19 integration, 47 e2e.

## Caveats carried forward

- Not tried with the operator's configured model. A model that does not keep
  to the JSON protocol degrades to plain answers without proposals.
- AI is on in the operator's settings: after the restart to v0.25.0,
  `/api/chat/status` answered `{"enabled": true}` and the Chat view shows.

## Artifacts retired

None.
