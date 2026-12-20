# M29 - Closure Record

**Milestone:** M29 - Observe, Ask, Evolve
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M29.md`
**Specs:** `docs/specs/M29S1.md`, `docs/specs/M29S2.md`, `docs/specs/M29S3.md`
**Verification:** `docs/verifications/V-M29S1-01.md`, `docs/verifications/V-M29S2-01.md`, `docs/verifications/V-M29S3-01.md`
**Shipped:** v0.22.0 (M29S1: INC-36..38, commit `e0eeb68`), v0.23.0 (M29S2: INC-39..41, commit `ef74d7b`), v0.24.0 (M29S3: INC-42..44)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-36 | History readers for Mastodon and Bluesky (`apis.OwnPost`) | v0.22.0 |
| INC-37 | Observe store (schema v14), window and brand rules, cards | v0.22.0 |
| INC-38 | Suggestion actions, weekly `observe` job, routes, Suggestions view | v0.22.0 |
| INC-39 | Draft origin (schema v15, `core/origin.py`) | v0.23.0 |
| INC-40 | Setup quest line, quests, read-only scorecard and their actions | v0.23.0 |
| INC-41 | `/api/progress`, `show_progress`, Setup/Quests/Scorecard cards | v0.23.0 |
| INC-42 | History readers for Threads, Farcaster, Nostr and Lens | v0.24.0 |
| INC-43 | Rewrite-note cards, `rewrite_hints` (`platform_texts`), prompt note | v0.24.0 |
| INC-44 | Posting streak with grace, weekly recap, This week card | v0.24.0 |

## Why the milestone existed

After a platform connected, Darkwire knew nothing about the operator's habits:
windows, brands and style stayed at defaults. M29 is Phase 4 of
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md` (with the §9 game parts):
Darkwire reads the operator's own posts, proposes changes as cards that run
one action each on acceptance, and shows progress against the operator's own
baseline.

## Acceptance (results at closure)

- With AI off, history produces window, brand and rewrite-note cards; accepting
  runs exactly one action and records `suggestion.accepted`; dismissing keeps a
  card closed until its input changes (`test_observe.py`).
- Six platforms read the operator's own posts of 90 days
  (`test_observe.py`, `test_observe_readers.py`).
- Quest line with unlocks and trust levels, quests, scorecard and bands that
  unlock nothing; drafts record their origin (`test_progress.py`).
- Streak with grace for declared breaks and halts; recap against the 90-day
  baseline (`test_progress.py`).
- Agents read cards, quests, scorecard, streak and recap; deciding and
  observing stay with the operator.
- `just verify` green at each slice (latest: 1676 unit + ai, 2 simulation,
  19 integration, 46 e2e).

## Caveats carried forward

- No history reader was tried against a live service; one real read per
  platform is the remaining check. Threads history has no numbers.
- Schema v15 reached the operator's database during development (a settings
  read in a one-off check opened it), with a verified backup first; drafts
  written before the restart to v0.23.0 have no origin.
- Bands use the plan's thresholds as constants; M31 makes them settings and
  lets them unlock something.

## Artifacts retired

None.
