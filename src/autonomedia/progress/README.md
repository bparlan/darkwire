# `progress/`

The setup quest line, quests and the read-only scorecard (M29S2; plan
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md` §3 Phase 4, §5, §9).

| Module | Holds |
|---|---|
| `ladder.py` | per platform: connected → checked → first post confirmed → reserve full → runway ≥ 14 days, each step's unlock, and the trust level (§5) |
| `quests.py` | gaps any front end can pick up: missing drafts, short reserves, waiting replies |
| `scorecard.py` | review outcomes per origin × platform × idea kind, the band reached and what the next needs |
| `streak.py` | weeks with a publish in a row; declared breaks and halts are grace (M29S3) |
| `recap.py` | last week against the operator's own 90-day weekly average, one suggestion (M29S3) |

- Everything here only reads. Trust levels describe state and add no switch;
  bands are reported, and unlock nothing until M31.
- The scorecard reads `contents.origin` (schema v15), which `save_content`
  fills from `core/origin.py`: `actions.registry.run` sets it for an action,
  `reserve.handle` for its rewrites; anything else is `operator`.
- Front ends: actions `progress.show`, `quests.list`, `scorecard.show`,
  `streak.show`, `recap.show` (all `read`, so agents may run them); route
  `GET /api/progress`; the This week, Setup, Quests and Scorecard cards on the
  Suggestions view. `show_progress` off hides everything but the scorecard,
  in the dashboard only.
