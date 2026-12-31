# `progress/`

The setup quest line, quests and the read-only scorecard (M29S2; plan
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md` §3 Phase 4, §5, §9).

| Module | Holds |
|---|---|
| `ladder.py` | per platform: connected → checked → first post confirmed → reserve full → runway ≥ 14 days, each step's unlock, and the trust level (§5) |
| `quests.py` | gaps any front end can pick up: missing drafts, short reserves, waiting replies |
| `scorecard.py` | review outcomes per origin × platform × idea kind, the band reached and what the next needs |
| `confidence.py` | bands at work (M31S1): scope keys, "likely fine" in review, approve a Trusted scope, the `confidence` job's band events |
| `delegation.py` | the Delegated band (M31S2): offer and its facts, the operator's switch, auto-approval with cap and exclusions, veto list, automatic demotion |
| `streak.py` | weeks with a publish in a row; declared breaks and halts are grace (M29S3) |
| `recap.py` | last week against the operator's own 90-day weekly average, one suggestion (M29S3) |

- Trust levels describe state and add no switch. Bands come from the
  scorecard with thresholds from settings (`confidence_*`); Familiar sorts a
  scope's passing drafts first in review, Trusted offers "approve all
  passing" for the scope (an operator action, `review.approve_scope`).
- Delegated (M31S2) is the only place ownwire approves without a click: it
  is offered after `confidence_delegated_days` clean at Trusted, switched on
  by the operator (`confidence.delegate`), capped per day, never for a first
  post, a new link or handle, or an edited idea, and every auto-approved
  draft waits `veto_until` (schema v16), which the scheduler view and the
  publish preflight both enforce. Any rejection or edit of one, a
  needs_review, a halt, engagement under baseline or a lost Trusted band
  switches it off (`confidence.demoted`).
- The scorecard reads `contents.origin` (schema v15), which `save_content`
  fills from `core/origin.py`: `actions.registry.run` sets it for an action,
  `reserve.handle` for its rewrites; anything else is `operator`.
- `onboarding.py`: what is left until the first post goes out by itself, for the
  platforms the operator chose (action `setup.next`, `read`). Nothing is stored.
- Front ends: actions `progress.show`, `quests.list`, `scorecard.show`,
  `streak.show`, `recap.show` (all `read`, so agents may run them); route
  `GET /api/progress`; the This week, Setup, Quests and Scorecard cards on the
  Suggestions view. `show_progress` off hides everything but the scorecard,
  in the dashboard only.
