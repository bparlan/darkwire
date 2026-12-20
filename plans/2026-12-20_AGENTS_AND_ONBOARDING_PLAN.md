# Plan — Agents, onboarding and one action layer

Date: 2026-12-20
Status: agreed (2026-12-20). Every decision in §8 is made. Each phase starts
on operator confirmation and becomes a milestone (M26–M31) with its own spec in
`docs/specs/`.
Process: lean, as in `2026-12-16_PUBLISHING_PLAN.md`. `just verify` is the
oracle, and each behaviour change gets a test.

## 0. Why

Darkwire works, but it is hard to start and closed to agents:

- **Setup** means pasting tokens, app passwords and keys into `.env`, and for
  Farcaster and (until `lens-login --external`) Lens, typing a recovery phrase
  into the CLI.
- **Agents** (Claude Code, ohmypi, other people's agents once the repo is open
  source) can only drive it by scraping human-oriented CLI output.
- **Tuning** (windows, caps, brands, cadence) waits for the operator to find the
  right setting; nothing learns from the operator's own accounts.

The goal is one coherent design where onboarding, everyday UX and agents are
the same thing seen from different sides, without making the app harder to run.

## 1. Design stance

1. **One action layer.** Every change Darkwire can make is a typed action with
   a name, input, output and a permission class. The dashboard, the CLI, the
   MCP server, the onboarding cards and the chat all call these actions;
   nothing writes around them.
2. **The operator approves.** Agents and AI may read and draft. Approving,
   publishing and changing settings stay with the operator unless the operator
   grants more later (§8). This matches the current AI policy in `AGENTS.md`.
3. **Quiet by default.** Darkwire never interrupts. Findings wait as cards in
   one place, each with evidence and a proposed answer; ignoring a card keeps
   today's behaviour.
4. **Trust is earned in levels** that map onto gates Darkwire already has
   (§5): read-only, drafts, dry run, live per platform after the first-post
   confirmation.
5. **Operable without AI.** Every phase works with AI off. AI adds summaries and
   a chat front end; it never becomes required.
6. **No secret typed when a safer path exists.** Prefer the platform's own
   approval (OAuth, a QR approval in its app, a signature made in the
   operator's wallet or signer) over pasting a key.

## 2. Target architecture

```
                 ┌──────────── front ends ─────────────┐
 dashboard   JSON CLI   MCP server   onboarding cards   chat panel
     │           │           │              │                │
     └───────────┴───────────┴──────┬───────┴────────────────┘
                                    ▼
                    actions (typed, permission-classed)
            read · draft · suggest · approve · connect · settings
                                    │
         existing modules: core/database, scheduler, publish, apis,
              content, engagement, research, core/config/registry
```

- **Permission classes:** `read` (stats, queue, inbox, drafts), `draft`
  (ideas, drafts, rewrites), `suggest` (propose a setting or brand; creates a
  card, changes nothing), `connect` (start or finish a platform connection),
  `approve` and `settings` (operator only).
- **Callers carry an origin:** `operator`, `cli`, `mcp`, `chat`. The action
  checks the class against the origin's grant and records an event with the
  origin, so every agent change is auditable.
- **Where it lives:** a new `src/autonomedia/actions/` package. Actions are thin
  wrappers over existing functions (no new business logic). Async callers use
  them through `asyncio.to_thread`, as the event-loop guard in
  `tests/conftest.py` requires.

## 3. Phases

### Phase 1 — Action layer, JSON CLI, agent guide (M26) · agreed

- `actions/` with the first set: ideas (list, create, edit, archive), drafts
  (list, generate, rewrite, edit), queue and schedule (read), stats, inbox,
  alerts, brands (list, suggest), settings (read; write = operator).
- CLI: every read command gets `--json` (stable field names, one error schema:
  `{"error": {"code", "message", "hint"}}`), non-zero exit codes per error
  class, `--yes` / non-interactive flags, and `autonomedia-ideas commands
  --json` listing commands with their arguments.
- `docs/AGENT_GUIDE.md` (and a skill file) telling an agent how to drive
  Darkwire: the commands, the permission classes, what needs the operator.
- **Acceptance:** an agent with only a shell can list the queue, add an idea,
  generate drafts and read stats with JSON output, and cannot approve. A
  contract test fails when a command lacks `--json` or the command list drifts.

### Phase 2 — Local MCP server (M27) · agreed

- `autonomedia-mcp` (stdio) exposing the `read`, `draft` and `suggest` actions
  as tools, generated from the same action registry as the CLI.
- No HTTP and no remote access: the MCP client starts it on the operator's
  machine (Claude Code, ohmypi, other MCP clients).
- **Acceptance:** Claude Code can add an idea and draft it through MCP; a tool
  call outside the granted classes is refused with a clear message and
  recorded; the tool list and the CLI command list come from one registry.

### Phase 3 — Shared connect flow (M28) · agreed

One `connect` action per platform, driven from the dashboard ("Connect"
buttons) or the CLI (`autonomedia-ideas connect <platform>`), later by an
agent. Per platform, safest first:

| Platform | Today | Target |
|---|---|---|
| Lens | phrase, or `lens-login --external` | external signing (done 2026-12-20); a "Sign in with wallet" button in the dashboard; manager-wallet guidance |
| Farcaster | custody phrase signs the signer request | the operator signs the key request in their own wallet (as Lens), then approves the signer in the Farcaster app by QR |
| Nostr | private key in `.env` | remote signer (NIP-46 "bunker"): Darkwire holds no private key |
| Mastodon | paste a token | OAuth: authorize on the operator's own instance |
| Bluesky | app password | atproto OAuth; app password kept as fallback |
| Threads | paste a token | Meta login (OAuth) and token exchange |
| X, LinkedIn, Facebook | Buffer API key, or browser profile | keep (Buffer key; browser connect as today) |

- Each connection ends with the existing checks: API probe or session check,
  then the first-post checklist.
- **Verify before building:** NIP-46 client support, atproto OAuth for a local
  app, and the redirect setup each OAuth provider allows for `127.0.0.1`.
- **Acceptance:** each migrated platform connects without the operator typing
  a key or phrase into Darkwire; the old path stays as a documented fallback.

### Phase 4 — Observe, ask, evolve (M29) · agreed

- **Observe (read-only):** after a platform connects, read the operator's own
  posts of the last 90 days and their numbers through the platform API (the
  engagement readers already do most of this) and store them locally.
- **Findings → cards:** rules over that history produce cards with evidence
  and a proposed answer, for example:
  - usual posting hours → "Use 9–11 as your Bluesky window?"
  - frequent handles and names → "Add @acme-labs to your brands?"
  - typical length and hashtag habits → rewrite hints;
  - what performed → "Posts with links do worse on Bluesky; shorter versions?"
- **Answering a card** runs one `settings` or `brands` action as the operator;
  ignoring it changes nothing. Cards live in one place (a "Suggestions" tab next
  to the replies inbox) and carry their source data.
- **Evolve:** a weekly pass (a worker job) re-runs the rules on new data; AI may
  add a short summary (analytics summarization is permitted today).
- **Trust levels (§5)** are shown as a progress strip: where the operator is,
  and what unlocks next. The setup quests and capability unlocks of §9 live
  here too.
- **Scorecard (read-only):** the confidence signals of Phase 6 start being
  computed and shown, so the record exists before anything can unlock.
- **Acceptance:** with AI off, connecting a platform with history produces at
  least the window and brand cards; accepting one changes exactly that setting
  and records an event; nothing is posted or approved by any card.

### Phase 5 — Chat panel (M30) · agreed (policy amended)

- A chat panel in the dashboard that answers from real data ("why did nothing
  post yesterday?", "what worked this week?") and turns requests into the same
  actions as proposed action cards ("Create 3 drafts", "Set window 9–11"),
  each confirmed by one click.
- The model sees action descriptions and read results only; code executes the
  confirmed action. The model never runs the scheduler, the queue or the
  browser.
- Uses the existing AI gateway (`ai/freellmapi`); off when AI is off.
- **Acceptance:** every change made from the chat appears as a confirmed action
  with origin `chat` in the event log; with AI off the panel is hidden and
  nothing else changes.

### Phase 6 — Confidence spectrum: earned auto-approve (M31) · agreed

Auto-approve is earned per scope from a measured track record, offered to the
operator when the record is good enough, never switched on by Darkwire, and
withdrawn automatically when the record slips. This follows the
"earn autonomy with evidence" pattern: start supervised, widen only on measured
results, a human approves each step up, and demotion is automatic.

- **Scope:** platform × idea kind (for example "Mastodon, recurring"), and
  per origin (drafts written by the model through the reserve, by the chat, by
  an MCP agent each keep their own record). Never global.
- **Signals (all already stored or derivable):**
  - review outcome of each draft in scope: approved unchanged, approved after
    an operator edit, rejected;
  - mechanical checks (`content/checks.py`) passing;
  - publish outcome: published, `needs_review`, failed, halts;
  - engagement against the operator's own 90-day baseline (§8.1).
- **Bands (the spectrum):**

  | Band | Unlock (all in scope) | What changes |
  |---|---|---|
  | 0 Learning | default | every draft reviewed one by one |
  | 1 Familiar | ≥ 15 reviewed, ≥ 80 % approved unchanged | drafts sorted "likely fine" first in review |
  | 2 Trusted | ≥ 30 reviewed over ≥ 14 days, ≥ 90 % unchanged, no rejection in the last 10 | "approve all passing" for the scope in one click (exists: `review.approve_passing`) |
  | 3 Delegated | Band 2 for ≥ 14 more days, no `needs_review` or halt, engagement ≥ baseline | **offered**: auto-approve in scope, turned on by the operator |

  Thresholds are named settings (`core/config/registry.py`) with these
  defaults; the numbers are starting points to tune, not truths.
- **Guardrails while delegated:** a daily cap per scope; every check must
  pass; an auto-approved draft waits a veto window (default 6 h, a setting)
  before it can be scheduled, listed in the rail; never for a platform's first
  post, a link or brand mention new to the ledger, or an operator-edited idea.
- **Demotion (automatic, recorded as an event):** rejecting or editing an
  auto-approved draft, any `needs_review` or halt in scope, or engagement
  falling below baseline over a week drops the scope one band; the operator
  sees why.
- **Agents read it:** the scorecard is a `read` action, so an agent (MCP,
  chat) can see its own record per scope, its approval rate, the reasons of
  rejections, and what the next band needs, and draft better.
- **Acceptance:** no scope reaches Band 3 without meeting its thresholds and
  an explicit operator switch; one rejection of an auto-approved draft demotes
  the scope and records `confidence.demoted`; with AI off nothing changes.

### Roadmap (not scheduled) — HTTP API with scoped tokens

Documented `/api` with scoped tokens for agents on other machines and any
future hosted or paid version; an optional UTCP manual on top of it. Not built
until there is a concrete remote use: today the API is loopback-only with no
login, by design.

## 4. Interfaces considered (2026-12-20)

- **JSON CLI:** cheapest, works for any agent with a shell; Phase 1.
- **MCP:** the mainstream agent-tool standard with native client support;
  discoverable tools and per-tool control; Phase 2.
- **HTTP API:** needed only for remote agents or a hosted product; roadmap.
- **UTCP:** describes an existing API for direct calls; no native provider
  support yet; revisit after an HTTP API exists.
- **ACP:** Zed's Agent Client Protocol connects editors to coding agents (not
  Darkwire's case); IBM's Agent Communication Protocol merged into A2A.
- **A2A:** only if Darkwire becomes an agent others delegate to; stays in the
  roadmap backlog.

## 5. Trust levels (onboarding ↔ existing gates)

| Level | What Darkwire does | Existing gate |
|---|---|---|
| 0 Observe | reads the operator's own posts and numbers | platform connected; nothing written |
| 1 Draft | writes drafts the operator reviews | review queue; approval is per draft |
| 2 Rehearse | the scheduler runs in dry mode | `SCHEDULER_MODE=dry` |
| 3 Live | publishes approved drafts, one platform at a time | first-post confirmation per platform; `PUBLISH_ENABLED`, `PUBLISH_PLATFORMS` |

Levels describe the state; they do not add new switches.

## 6. Privacy

- Only the operator's own accounts are read; nothing is sent anywhere except
  the platform APIs already in use and, when AI is on, the configured gateway.
- Observed history is stored in the local database and covered by retention.
- Cards show the data they were derived from.

## 7. Risks

- **Scope creep in the action layer:** start with the actions Phase 1 needs;
  the dashboard migrates to them gradually.
- **OAuth friction for a local app:** some providers restrict redirect URIs;
  keep pasted-token fallbacks.
- **Chat over-reach:** mitigated by proposal cards and permission classes;
  the policy amendment (§8.2) states the boundary.
- **Card noise:** at most a few open cards at a time, ranked by expected effect;
  dismissing a card suppresses it until the data changes.
- **Complacency at high bands:** every correct auto-approval teaches the
  operator the next one is fine. Mitigated by the veto window, automatic
  demotion and a weekly sample of auto-approved posts in the recap.

## 8. Decisions (made 2026-12-20)

1. **Observation scope:** the operator's own accounts, the last 90 days.
2. **AI policy amendment:** applied to `AGENTS.md` → AI policy → *Proposals*:
   "AI may propose operator actions; code executes them only after the
   operator confirms."
3. **Agent grants:** agents stay at `read` + `draft` + `suggest`; approval
   becomes earned per scope through the confidence spectrum (Phase 6), offered
   to the operator and never self-granted.
4. **Card placement:** a "Suggestions" tab beside the replies inbox, with a
   count in the rail.

## 9. Gamification (the whole app, agent-friendly)

Darkwire is a single-operator tool, so the game is against the operator's own
baseline, never a leaderboard. The research consensus is clear on what to
avoid (pressure notifications, streaks that shame a missed day, points with no
meaning, rewarding opens over outcomes) and on what works (progress bars during
setup, unlocks that add real capability, honest feedback).

- **Setup quest line:** the trust levels (§5) as a progress strip per
  platform: connected → checked → first post confirmed → reserve full →
  runway ≥ 14 days. Each step says what it unlocks.
- **Capability unlocks, not badges:** an "achievement" is a real change, for
  example "Mastodon recurring reached Trusted: approve all passing in one
  click", or "Runway 30 days: you can take a week off". The confidence bands
  (Phase 6) are the main unlock path.
- **Cadence kept, not app opens:** the one streak counts weeks in which the
  scheduler published what was due on schedule. It has grace: sleep, a halt
  the operator set, or a declared break never breaks it. No reminder pushes.
- **Personal bests:** the weekly recap compares the week with the operator's
  own 90-day baseline (engagement, cadence, replies answered), with one
  suggestion card at most.
- **Quests for agents:** gaps become quests any front end can pick: "the
  reserve for Ideas X on Bluesky is short (2 of 5)", "no draft yet for the
  launch idea on Lens", "3 replies wait". Agents list them through a `read`
  action and work them with `draft` actions; finishing one is visible in their
  scorecard. The operator sees the same list.
- **Agent scorecard:** per origin and scope: drafts written, approval rate,
  edits needed, rejections and their reasons, current band and what the next
  needs. It is the feedback an agent needs to get better, presented as a game.
- **Off switch:** one setting hides the streak, recap and quests; the
  confidence spectrum stays, because it is a safety mechanism.

Phases: the quest line, unlocks and quests ship with Phase 4 (M29); the
scorecard starts read-only in Phase 4 and drives unlocks in Phase 6 (M31).

## 10. Status log

- 2026-12-20: `lens-login --external` implemented (first item of Phase 3).
  Phases 1–3 agreed; HTTP API moved to the roadmap; Phases 4–5 proposed.
- 2026-12-20: decisions made (90 days; policy amended; earned approval through
  a confidence spectrum; Suggestions tab). Phase 6 and the gamification
  section added. Plan agreed.
- 2026-12-20: M26 closed (v0.18.0): `actions/`, `actions` and `do` commands,
  agent guide and skill file.
- 2026-12-20: M27 closed (v0.19.0): `autonomedia-mcp`, tools from the action
  registry, agent origin enforced.
- 2026-12-20: M28S1 shipped (v0.20.0): connect flows for Lens, Farcaster and
  Mastodon, Connect dialog, stored credentials.
- 2026-12-20: M28 closed (v0.21.0): Threads OAuth, Bluesky OAuth (DPoP) and a
  Nostr remote signer (NIP-46) join the connect flow.
- 2026-12-20: M29 opened; M29S1 shipped (v0.22.0): own-post history for
  Mastodon and Bluesky, window and brand cards, Suggestions tab, weekly job.
- 2026-12-20: M29S2 shipped (v0.23.0): setup quest line with unlocks and trust
  levels, quests for operator and agents, read-only scorecard (drafts record
  their origin).
- 2026-12-20: M29 closed (v0.24.0): history readers for Threads, Farcaster,
  Nostr and Lens; rewrite-note cards; posting streak with grace; weekly recap.
- 2026-12-20: M30 closed (v0.25.0): chat panel; answers from reads code runs,
  changes as proposals confirmed by the operator (origin `chat`).
- 2026-12-20: M31 opened; M31S1 shipped (v0.26.0): thresholds as settings,
  "likely fine" first in review, approve a Trusted scope, band events.
- 2026-12-20: M31 closed (v0.27.0): Delegated band; auto-approve offered on a
  clean record, switched on by the operator, vetoable, demoted automatically.
  Every phase of this plan has shipped; the HTTP API stays on the roadmap.
