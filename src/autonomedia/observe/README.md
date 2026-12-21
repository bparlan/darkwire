# `observe/`

Observe, ask, evolve (M29; plan
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md` §3 Phase 4).

| Module | Holds |
|---|---|
| `store.py` | observe-facing names over `core/database/observations.py` (the SQL for `observed_posts` and `suggestions`, schema v14): save and prune posts, sync cards, decide or reopen a card, last read per platform |
| `rules.py` | pure rules over history → cards: posting windows, brands, rewrite notes (no I/O, no AI) |
| `job.py` | `observe` (read one platform), `refresh_cards`, the weekly worker job `observe` (a read with errors is due again after `OBSERVE_RETRY_HOURS`) |
| `cards.py` | `accept` (claim the card, run its action as the operator, reopen it if the action fails) and `dismiss` |

- Reads go through an API client's optional `history(client, since)` call
  (`apis.OwnPost`); Mastodon, Bluesky, Threads (no numbers), Farcaster,
  Nostr and Lens have one. Only the operator's own posts of the last 90 days
  are read and kept.
- A card names one action (`settings.set`, `settings.set_hint`,
  `brands.add`) and its input, with its evidence. A rewrite-note card names
  only its platform and note (`settings.set_hint` merges it into the map as it
  is then); accepting any card re-runs the rules so the others carry the new
  state. A decided card stays closed until its input changes; an open
  card the rules stop producing is deleted. At most `MAX_OPEN` show.
- Front ends: actions `suggestions.list` (read), `suggestions.accept`,
  `suggestions.dismiss`, `observe.run` (operator only); routes
  `/api/suggestions*`; the dashboard's Suggestions view
  (`frontend/static/suggestions.js`); the rail's `suggestions_open`.
- Adding a rule: a pure function in `rules.py` returning cards whose action is
  an existing registry action, wired into `rules.cards`, with tests. Never a
  card that publishes, approves or connects.
- Adding a platform: a `history` method on its API client returning
  `OwnPost`s, tests with a mock transport.
