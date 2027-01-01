# AUTONOMEDIA — SPEC.md

The current functional contract. It supersedes SPEC v1 (`_archive/legacy/docs/SPEC-v1.md`,
the M0–M18 era: rewrite pipeline, publishing scheduler, Postgres/Redis, React dashboard —
all retired).

Per-milestone contracts live in `docs/milestones/`, technical specs in `docs/specs/`,
verification contracts in `docs/verifications/`. This file states what the system is, and
what it must not become.

## Purpose

A local-first authoring workspace for a solo creator: capture or import ideas, generate one stored
draft per platform, review and edit them in a local rail UI, approve/pause each draft, observe
connection health, and let a paced scheduler publish one approved draft at a time. Publishing is
off by default and requires both `PUBLISH_ENABLED=true` and an explicit live scheduler or a manual
publish action.

Nothing types or clicks a submit control outside `src/autonomedia/publish/`.

## Capabilities (shipped, `0.17.0`)

| Capability | Surface |
|---|---|
| Capture and list ideas | `POST /api/ideas`, `GET /api/ideas?q=&status=&platform=&batch_id=`, `GET /api/ideas/summary` (needs review, drafts, approved), `GET /api/ideas/{id}/posts` |
| Set an idea's repeat policy | `POST /api/ideas/{id}/policy` accepts `{"cooldown_hours":…, "lifetime_days":…}`; `POST /api/ideas` accepts both fields. Schedule rows carry `cooldown_hours`, `lifetime_days`, `expires_at` and `retired`. |
| Read and edit the contents matrix | `GET /api/contents?latest_only=&q=&platform=&status=`, `PUT /api/contents/{idea_id}/{platform}` — rows carry character budgets and unresolved-brand warnings |
| Inspect every stored spec and re-render | `GET /api/contents/{idea_id}/{platform}/variants`, `POST /api/contents/{idea_id}/{platform}/rerender` -> appends a new unapproved spec |
| Maintain the brand ledger | `GET|POST /api/brands`, `PATCH /api/brands/{key}` (`display_name` and/or `hashtag`), `PUT /api/brands/{key}/handles/{platform}`, `POST /api/brands/{key}/recheck|archive|unarchive`; `GET /api/brands/tokens` and `/coverage` feed the rail |
| Resolve handles per platform | `{{brand:<key>}}` tokens resolve before rendering, case-insensitively; a known brand uses its platform handle, or its stored baseline hashtag (defaulting from the display name, for example `#Kalshi`) when that platform has no handle; an unknown key renders `⟨unresolved:<key>⟩`, reports a warning and blocks publish with `409` |
| Approve, pause or resume one stored draft | `POST /api/contents/{content_id}/approve`, `/pause`, `/resume` — rows are approved one at a time; an edit revokes every earlier approval for that idea/platform; each answer carries the row's `state` |
| See and filter a draft's state | `GET /api/contents?status=<state>` with one of `draft`, `approved`, `eligible`, `published`, `used`, `paused`, `needs_review`, `failed`, `archived` (422 otherwise); the *All drafts* state filter; the chip on every draft. Publish now shows on `approved`, `eligible` and `failed` only |
| Bulk approve an idea's drafts | `POST /api/ideas/{id}/approve-drafts`; pause/resume all via `/api/ideas/{id}/pause` and `/resume` |
| Enable or disable publishing for one idea/platform | `POST /api/ideas/{id}/platforms/{platform}/publish` with `{"enabled": true|false}` — enabling approves the newest draft of the pair; disabling revokes every approval of the pair |
| Import an exported idea CSV | `uv run autonomedia-ideas import <csv> --batch <id> [--dry-run]` — derives platform sets, links, hashtags and mentions; re-imports change nothing |
| Generate missing drafts | `uv run autonomedia-ideas generate [--dry-run]` — writes one row per missing idea/platform with the model or the verbatim template; existing rows are never replaced |
| Compose a draft into a composer | scheduler compose path, `just compose-one-shot`, or `POST /api/ideas/{id}/compose/{platform}` — types only, never submits |
| Check a composer without posting | `POST /api/ideas/{id}/compose/{platform}` types the stored draft, reads the box back and screenshots it; `GET /api/ideas/{id}/compose/{platform}/evidence.png` serves that screenshot |
| Watch the runtime from the left panel | `GET /api/rail` — version, mode, safe mode, scheduler heartbeat (`running`/`stale`/`stopped`/`never`), next up, one signal per platform with today/cap, counts, alerts, `needs` (the cards of Today), the next posts and newest replies; local reads only, never probes |
| Open the Today page | `GET /api/today`: the next posts of the forecast and the last 24 hours; `next: null` with a reason when the forecast fails |
| See how posting went | `GET /api/stats?days=` (1–365), the Results page (Details), `autonomedia-ideas stats [--days N] [--json]` — posts per platform per local day, publish outcomes (published, failed, signed out, ambiguous), median click-to-proof seconds, probe refusals, queue, fresh runway (how long the approved never-published drafts last at the ideas' own pace, at most the daily cap), recurring compliance (ideas of kind `recurring` inside their longest gap, default 30 days, per targeted platform) |
| Review drafts | the Review page, one idea at a time (`Enter` takes the step, `1`–`9` drop, `e` edit, `r` new version, `z` undo), `GET /api/review/ideas[?idea_id=]`, `POST /api/review/decide`, `POST /api/review/undo`, `POST /api/review/restore`; shared texts `POST /api/texts/write`, `PUT /api/texts`; the flat list `GET /api/review[?idea_id=]`, `POST /api/contents/{id}/reject`, `POST /api/ideas/{id}/approve-passing`, CLI `review [--idea ID] [--json]`, `reject <content_id>`, `approve-passing <idea_id>` |
| See the rewrite reserve | `GET /api/reserve` (reserve size, hourly use, why it is paused, short pairs, queued jobs), CLI `reserve [--run] [--json]` (`--run` writes due variants now), the rail's *Reserve* count; settings *Rewrite reserve* and *Rewrites per hour* |
| Archive or bring back an idea | `POST /api/ideas/{id}/archive` and `/unarchive`, `GET /api/ideas?archived=true`, CLI `archive <idea_id> [--undo]`, **Archive idea** / **Unarchive idea** on the idea detail and *Archived* in the Ideas filter; drafts and posting history are always kept |
| Make an idea one-shot or recurring | `POST /api/ideas/{id}/kind` with `{"kind": "one_shot"|"recurring", "max_gap_days": N|null}` (omitted keeps the gap; `null` follows `recurring_max_gap_days`), `kind` and `max_gap_days` on `POST /api/ideas`, CLI `kind <idea_id> [one_shot|recurring] [--max-gap DAYS | --default-gap]`, **Make recurring** / **Make one-shot** on the idea detail |
| Supervise the first post per platform | `GET /api/first-post` (checklists, plan order), `GET /api/first-post/{platform}`, `POST /api/first-post/{platform}/confirm` (409 without a published post with a link) and `/unconfirm`, CLI `first-post [platform] [--confirm] [--undo REASON]`, the checklist on each Platforms card |
| Inspect the publish queue | `GET /api/schedule`, `POST /api/schedule/probe` (probes sessions first), `GET /api/schedule/next`, `autonomedia-ideas schedule` |
| Pause and halt | `POST /api/contents/{id}/pause` and `/resume`, `POST /api/ideas/{id}/pause` and `/resume`, `POST /api/schedule/halt` and `/clear-halt` (optional `{"platform": …}`; without it the global halt), CLI `pause`/`resume`/`halt`/`clear-halt` |
| Set the scheduler mode from the rail | `POST /api/schedule/mode` with `{"mode": "off"|"dry"|"live"}` — writes the `scheduler_mode` setting; a running loop reads it on its next tick |
| Research hot topics (Phase 7) | **Research now** on the Topics page or `POST /api/research/runs` (queues one run; `200` returns the run already active), `GET /api/research/runs`, `GET /api/research/runs/{id}` (topics with cited items, matched brands and ideas), `GET /api/research/sources`; CLI `autonomedia-ideas research [run|list|show ID] [--json]`. Sources and watch terms are Research settings. **Use topic** opens a prefilled one-shot idea; `POST /api/ideas` takes `source_topic_id` |
| Tune operator settings | `GET /api/settings`, `PUT /api/settings` (`{"values": {...}}`, all or nothing, `422` names each refused key), `DELETE /api/settings/{key}` (back to `.env` or default); one platform's part: `PUT /api/connections/{platform}/settings`; Setup → Settings and the platform cards; CLI `autonomedia-ideas settings [list|get|set|reset]`. One registry (`src/autonomedia/core/config/registry.py`) declares every key; resolution is safe mode > saved > `.env` > default |
| Publish one approved draft | **Publish now** on an approved draft in *All drafts* (asks first), or `POST /api/contents/{content_id}/publish` -> `202`; `GET` on the same path returns the latest publish attempt (`attempting` / `published` with its link / `failed` / `needs_*`), which the page follows; explicit retry via `/retry` with `confirm=true` |
| Run the scheduler | `autonomedia-ideas run --mode off` (or `dry`, `live`); `SCHEDULER_MODE` defaults to `off` |
| Connection health per platform | `GET /api/connections` — `green` / `stale` / `expired` / `uninitialized` with reason and source, from `core/sessions.session_state()`, no browser launch; `POST /api/connections/{platform}/refresh` checks one platform now (one headless browser) |
| System health | `GET /api/health` — version, database and section status, no browser launch |
| Operator UI | `frontend/public/index.html` + `frontend/static/app.js` (vanilla, no build step) |
| Platform coverage | six connectable/composable handlers: `mastodon`, `linkedin`, `x`, `threads`, `bluesky`, `facebook_pages`; `PUBLISH_PLATFORMS` defaults to `mastodon` |
| Operator CLI | `just init-db`, `just connect`, `just revoke`, `just start` (dashboard + scheduler, one process), `just run-scheduler` (loop only), `just install-agent` / `uninstall-agent` / `agent-status` (start at login) |

Draft text is model-written once per idea/platform: explicit `{{brand:key}}` tokens are
resolved to that platform's ledger handle first, `ai/freellmapi` may then rewrite the resolved
text, and `content/render.py` applies the platform's formatting rules before the result is stored
in `contents`. Preview, compose and publish then read that stored row, so the reviewed text and
the typed text are the same bytes. A known brand with no handle for that platform resolves to its
stored baseline hashtag (defaulting from the display name, for example `#Kalshi`) instead of an
unofficial account; an unknown brand stays visible as `⟨unresolved:key⟩`, and publish refuses it
with a `409`.
`AUTONOMEDIA_LLM=off` skips the model and renders the idea verbatim.

## Invariants

These are requirements, not descriptions; each has a test in
`tests/unit/test_scheduler_retry.py`, `tests/unit/test_publish_*.py`,
`tests/unit/test_contents_approval.py`, `tests/unit/test_brands.py`,
`tests/unit/test_draft_brands.py`, or `tests/integration/test_publish_e2e.py`.

- **INV-1 — No publish without explicit enablement.** A timer may select and publish only when
  `SCHEDULER_MODE=live`, `PUBLISH_ENABLED=true`, and the platform is in `PUBLISH_PLATFORMS`.
  Otherwise the scheduler composes nothing on its own and every compose path types only.
  The single submit click lives in `src/autonomedia/publish/browser_flow.py`.
- **INV-2 — Credentials stay out of the database and the settings.** A browser platform's
  sign-in lives in its browser profile. An API platform's secrets (tokens, app passwords,
  signer and Buffer keys) are read from `.env` only and never go through the settings
  registry, the database or the API. The only credential files written are the Threads and
  Lens token stores (`runtime/api_tokens/*.json`, mode `0600`, refreshed by their clients).
- **INV-3 — Drafts are written once and stored.** The model runs only while generating a missing
  idea/platform row and never in the compose or publish path; preview, compose and publish read
  the same `contents` row, so the composer receives exactly what was reviewed.
  `AUTONOMEDIA_LLM=off` renders the idea verbatim with no network call.
- **INV-4 — Health is side-effect free.** `GET /api/health` and `GET /api/connections` never
  launch a browser. Routes that do (`POST /api/connections/health`,
  `POST /api/schedule/probe`) are POSTs; `GET /api/schedule?probe=true` answers 405.
- **INV-5 — One version source.** `src/autonomedia/__init__.py:__version__`.
- **INV-6 — One click, one attempt, one outcome.** A content claim is atomic; the attempt row
  is written before the browser launches (a browser publish takes its profile lock first). A
  partial unique index (`ux_post_history_attempting`) allows one `attempting` row per content;
  there is no unique index on `published` rows: inside its locked read the claim itself refuses
  a content that already has a `published` attempt (unless the CLI's `--repost`) or whose
  latest attempt is `needs_review` (unless an operator's explicit retry or `--repost`).
  `published` requires a permalink or timeline proof (the whole post text, and a post time after
  the click where the site shows one), otherwise the outcome is `needs_review` and that platform
  is halted with no automatic retry: the schedule view blocks a draft whose latest attempt
  needs review and the scheduler's preflight refuses it, even after the halt is cleared.
  Anything that fails before the click is `failed` ("nothing was clicked"), never a halt.
- **INV-7 — Publish is outside the compose retry budget.** No publish path increments
  `attempt_count` or trips `MAX_ATTEMPTS`.
- **INV-8 — Approval binds to the approved text.** Editing a draft appends a new spec row and
  clears the earlier approval; the publish gate refuses until the operator approves that row.
  Pausing preserves approval but removes eligibility; resuming requires an approved row.
- **INV-9 — One schedulable unit per tick.** `select_next` returns at most one content; repeat
  interval, platform caps, platform/global gaps, the link window and pauses are all evaluated
  from the same snapshot the UI displays.
- **INV-10 — Brand handles are data, never guesses.** Handles come only from
  `brands`/`brand_handles`. An explicit `{{brand:<key>}}` resolves case-insensitively for the
  target platform, no code path detects handles from free text, a known brand without a platform
  handle resolves to its stored baseline hashtag (derived from the display name when blank), and an
  unknown key is stored as `⟨unresolved:<key>⟩` and rejected by the publish gate. A handle edit
  never mutates a stored draft; only an explicit re-render appends a new unapproved spec.
- **INV-11 — Only this machine and this page drive the API.** The server binds `127.0.0.1` by
  default; a `Host` outside loopback plus `AUTONOMEDIA_ALLOWED_HOSTS` is refused with `400`; any
  request, of any method, whose `Sec-Fetch-Site` is not `same-origin`/`none`, or whose `Origin`
  differs from `Host`, is refused with `403`, except a cross-site link navigating to a non-`/api`
  page (some GETs launch signed-in Chromium) (`src/autonomedia/web/guard.py`,
  `tests/unit/test_request_guard.py`).
- **INV-12 — Settings are declared once and the brake beats them.** Every operator-tunable value
  is a `SettingSpec` in `core/config/registry.py`; the API, the Settings page, the CLI and the
  `Settings` properties all read that registry. A save validates every value before writing any.
  `AUTONOMEDIA_SAFE_MODE=1` forces `publish_enabled` off and refuses saving it
  (`tests/unit/test_settings_registry.py`, `tests/unit/test_settings_api.py`).
- **INV-13 — One scheduler per database, from any directory.** `autonomedia` runs the
  dashboard and the loop in one process under an exclusive `flock` on `autonomedia.lock` next to
  the database; a second app or a standalone scheduler exits `1` naming the owner. The kernel
  releases the lock on exit, so a crash never strands it. Shutdown stops the loop between ticks,
  never mid-publish (60 s grace). Default and relative paths resolve from the project root, never
  the working directory (`tests/unit/test_runtime_process.py`).
- **INV-14 — The schema only moves forward, and never without a verified copy.** Schema
  changes are numbered migrations recorded in `PRAGMA user_version`; a database newer than the
  code is refused. A database holding data is backed up, and the backup passes
  `integrity_check`, before the first pending migration runs; restore verifies its source and
  backs up the current file first. The fresh schema equals `tests/fixtures/schema/v<LATEST>.sql`
  (`tests/unit/test_migrations_backups.py`).
- **INV-15 — Every runtime step leaves an event.** Publish claims and outcomes, halts and
  resumes, scheduler decisions, probe verdict changes, compose results, setting changes,
  backups and process start/stop each write one `events` row of a registered kind; a publish
  outcome and its event commit together. Unknown kinds are refused
  (`tests/unit/test_events.py`).
- **INV-16 — Logs are kept, bounded and single-writer.** The process holding the instance
  lock writes every record, uvicorn's included, as JSON lines to
  `storage/logs/autonomedia.jsonl`, rotated by size with a fixed number of old files; under
  launchd its stderr carries warnings and errors only (`tests/unit/test_logging.py`).
- **INV-17 — The scheduler loop proves it is alive.** Every pass of the loop, halted or off
  included, overwrites one heartbeat (time, loop state, mode, pid); a clean stop writes
  `stopped`. The rail calls it `stale` once the beat is older than two ticks plus a publish
  grace (`tests/unit/test_rail.py`).
- **INV-18 — Retention archives, it never silently loses history.** Once a day the
  maintenance loop moves events older than `events_days` to
  `storage/archive/events/events-YYYY-MM.jsonl.gz` and deletes them only after the archive is
  written; it deletes screenshots older than `screenshots_days` except the evidence of a
  published post. `post_history` is never pruned (`tests/unit/test_retention.py`).
- **INV-20 — A failure halts its own platform (D6).** Signed out, an ambiguous outcome, an
  interrupted attempt and three failures in a day set `halt:<platform>`; only that platform's
  rows are blocked and the loop keeps ticking for the others. The operator's Halt now and CLI
  `halt` without `--platform` stay global. Clearing is per platform; an explicit operator
  publish is not blocked by either halt (`tests/unit/test_platform_halt.py`).
- **INV-21 — One browser identity (F11).** Every `BrowserProvider` launch, headed or headless,
  runs the full Chromium (`channel="chromium"`) with the host fingerprint: Chrome's reduced user
  agent whose major is the Chromium Playwright installed (its `browsers.json`), and a fixed
  1440×900 viewport. A site sees no `HeadlessChrome` token or brand, and the user agent agrees with
  `Sec-CH-UA` (`tests/unit/test_browser_identity.py`, `tests/integration/test_browser_identity_live.py`).
- **INV-22 — No automatic post before a supervised one (P2.4).** The scheduler skips a
  publishable platform until the operator confirms its first post, which needs a published post
  with a link; the confirmation is a `runtime_flags` row (`first_post:<platform>`) plus a
  `platform.confirmed` event. A manual publish is not gated. Each step of the checklist is derived
  from recorded history (`tests/unit/test_first_post.py`).
- **INV-23 — One content state (P3.2, D1).** A content row's state is answered only by
  `core/content_state.content_state()`: `draft → approved → eligible → published → used`, side
  states `paused`, `needs_review`, `failed`, `archived`. It reads the facts
  `database.CONTENT_FACT_COLUMNS` selects; *eligible* is the scheduler's own verdict
  (`lifecycle.py`). A spent variant is *published* while it is the newest spec and *used* once a
  fresh rewrite supersedes it; a superseded spec that never posted, and every draft of an archived
  idea, is *archived*. The Contents and Ideas APIs return it as `state` (and filter on it with
  `status=`), queue rows as `content_state`, and the rail counts from it; no other draft-state
  derivation remains (`tests/unit/test_content_state.py`).
- **INV-24 — A variant posts once per platform (P3.3, D3).** A content row with a published post is
  spent: the scheduler blocks it (`variant spent; a repeat needs a fresh rewrite`) and every
  publish trigger refuses it with `409 already published`; only `autonomedia-ideas publish
  --repost` forces the same text again. Repeat pacing (`cooldown_hours`, the pool stretch and, on a
  platform without room, the doubling) runs per idea and platform, so a fresh rewrite waits out the cadence its predecessor
  started (`tests/unit/test_scheduler_retry.py`).
- **INV-25 — Nothing deletes an idea (P3.3, D9).** `POST /api/ideas/{id}/archive` sets
  `ideas.archived_at` (schema v4) and keeps every draft and posting-history row; an archived idea
  leaves the Ideas list (`?archived=true` lists them), the queue and recurring compliance, and
  `/unarchive` brings it back whole. There is no delete route (`tests/unit/test_idea_archive.py`).
- **INV-26 — Variants are lines (P4.1, D11).** `contents.replaces` (schema v5) names the row an
  edit replaced. An edit continues one variant's line (`PUT /api/contents/{idea}/{platform}` with
  `replaces`, default the newest live row) and revokes only that line's approval; a reserve rewrite
  starts a new line and revokes nothing, so several approved variants of a pair can wait their
  turn. A row is live (`is_latest`) while nothing replaces it; superseded rows never enter the queue.
- **INV-27 — The rewrite reserve writes, never approves (P4.1, D11).** One background worker drains
  the `jobs` table (schema v6: one active job per kind and key, retries with backoff, `job.failed`
  after the last attempt, crash recovery). The reserve keeps `variant_reserve` (default 0) live, unpublished
  variants per recurring idea and targeted platform, at most `rewrite_per_hour` model calls an
  hour, only while model rewrites are on. Each rewrite is asked to differ from the pair's earlier
  posts and is refused if the model did not write it or it repeats one; it is stored as a draft
  (`rewrite.generated` / `rewrite.failed`) for the operator to approve (`tests/unit/test_reserve.py`).
- **INV-28 — Mechanical checks before review (P4.2).** `content/checks.check_variant()` checks a
  body for the idea's exact link, no unresolved brand token, the platform limit, and freshness:
  `difflib` similarity below `similarity_threshold` (0.85) against the pair's other variants,
  compared without links, hashtags, mentions, case or spacing. A reserve rewrite that fails any
  check is not stored; `rewrite.rejected` names the failed checks and the job is retried later
  (a rejection counts against `rewrite_per_hour`). `GET /api/contents/{id}/checks` and CLI
  `checks <content_id>` show the same checks for any stored draft (`tests/unit/test_checks.py`).
- **INV-29 — Review approves or rejects; it never publishes (P4.3).** `GET /api/review` lists
  every live draft of a live idea with its checks and the pair's last published post, recurring
  ideas first. Reject (`POST /api/contents/{id}/reject`, schema v7 `contents.rejected_at`) keeps
  the draft, clears its approval, reads `archived`, leaves the queue and the reserve count (so the
  reserve writes a replacement) and records `content.rejected`; a published draft refuses with
  409, and approving a rejected draft undoes the rejection. `POST /api/ideas/{id}/approve-passing`
  approves an idea's queued drafts whose checks all pass and names the ones it skipped
  (`tests/unit/test_review.py`). The Review page works in steps of one idea (M36S1,
  `review_steps.py`): `decide` never approves a failing draft unless it is named in `anyway`, and
  `undo` returns a draft to review only while it has no posting attempt
  (`tests/unit/test_review_steps.py`).
- **INV-41 — Two texts per idea (M36S2).** Target platforms of one size (`content/texts.size_of`)
  get their drafts from one stored text (`texts`, `contents.text_id`); a size with one target keeps
  its own rewrite. The model writes brands as `@Name`, storage keeps `{{brand:key}}`, and each
  draft resolves them for its platform. Approval stays per draft row. A text that does not fit
  every platform it is for is refused, never cut. A model's text, shared or for one platform, may
  tag only accounts the operator named (`drafts.tag_check`). `POST /api/texts/write` and `PUT /api/texts`
  replace the named drafts and change no other (`tests/unit/test_texts.py`).
- **INV-42 — One refresh before a return, never unread (M36S3).** `refresh.py` writes one text per
  idea and size `refresh_lead_days` before the scheduler's own due date, only for pairs that posted
  and have no other text waiting; `contents.refreshes` (schema v21) names the posted draft, which is
  refreshed once. It is stored only when every platform's draft passes the checks. Bulk and automatic
  approvals leave it out. The schedule holds a text with the same words as an earlier post of the pair
  (`core/wording.py`: spacing, case and `#ad` do not count) for
  `REUSE_AFTER_DAYS` (60), and for good on X; a manual publish obeys the same hold
  (`tests/unit/test_refresh.py`, `tests/simulation/`).
- **INV-43 — One cause, one card (M37S1).** `today.needs()` is pure: it turns the alerts and counts the
  panel already read into cards, stops first. Overdue, due-soon and low-runway alerts are never cards of
  their own; they become the ideas to review, or the ideas that need a text. The Today page and the
  left panel show the same list. The panel never starts a forecast (`timeline.recent_picks`)
  (`tests/unit/test_today.py`).
- **INV-44 — Reversible actions do not ask, others do (M37S2).** Pause, resume, archive and approve run at
  once and offer their existing opposite as undo (`frontend/static/undo.js`); undoing an approval goes through
  `review.undo`, which refuses once a posting attempt exists. Posting, live mode, halting and disconnecting
  ask first. The dashboard has one mode switch, on Today (`tests/e2e/use_cases/test_undo.py`, `test_today.py`).
- **INV-45 — A campaign's texts take turns (M38S1).** `ideas.campaign_id` (schema v22) groups ideas; joining
  changes nothing else and is undone exactly (`campaigns.restore`). For recurring ideas the schedule holds a
  row while another text of its campaign has its turn on that platform (its share of the interval, or a
  sibling that waited longer and only needs time), and for a while after the topic posted on another
  platform (INV-65). Neither holds a pair near its longest gap or a manual publish
  (`tests/unit/test_campaigns.py`; the 30-day simulation asserts that no text and no topic posts twice in a row).
- **INV-46 — A bulk change is undone exactly, once (M38S2).** `POST /api/ideas/bulk` (action `ideas.change`)
  changes several ideas or none. What it replaced stays on the server; `POST /api/ideas/bulk/undo` puts back
  only fields that still hold what the change wrote, and gives a withdrawn approval back only to a draft that
  was not rejected and has no newer version. Agents get no undo and never change whether posts carry `#ad`
  (`tests/unit/test_bulk_change.py`).
- **INV-47 — A pasted text is read by code (M39S1).** `POST /api/ideas/read` (`quick.py`) stores nothing and asks
  no model. A link that looks like a referral gets a category with `#ad` when there is one, else *Referral links*; a brand's name
  alone never does. Joining a campaign needs `join_ideas`. The `write` job stores unapproved drafts only
  (`tests/unit/test_quick.py`).
- **INV-48 — The command box has no powers of its own (M39S2).** `commands.js` presses an existing button or
  calls the function behind it, so asking, undo and server checks stay the same. It never approves a draft,
  connects an account or edits the Brand Ledger (`tests/e2e/use_cases/test_command_box.py`).
- **INV-49 — A proposal card says all of the change, in code's words (v0.44.1).** `chat/wording.py` names the
  ideas and settings and lists every input; one it has no words for is listed by its own name
  (`tests/unit/test_chat_wording.py`). The model's reason is shown apart and marked.
- **INV-50 — A set time beats the rhythm, never the protection (M40S1).** `scheduler/pins.py`: a draft with
  `contents.pinned_at` waits for its time, then ranks first and skips the repeat interval, campaign waits, the
  link window and the posting windows. Caps, gaps, halts, sessions and content checks hold it; other rows wait
  where they would take its room; it lapses after `PIN_GRACE` (`tests/unit/test_calendar.py`, simulation `times`).
- **INV-51 — "New" in the Inbox means one thing (M40S2).** Unread, at most `NEW_DAYS` old, sender not in
  `muted_senders` (schema v24): the badge, the left panel, the quests and *Only new* read the same condition in
  `engagement/store.py`. Hiding a sender deletes nothing, does nothing on the platform and is undone whole; an
  unnamed sender cannot be hidden (`tests/unit/test_inbox.py`).
- **INV-52 — History shows by exception (M40S2).** `history.WORDS` lists the event kinds worth an operator's
  time; errors always show, and any other kind, a new one too, is technical until it gets words there
  (`tests/unit/test_history_results.py`).
- **INV-53 — A setting is in one place, a card changes one platform (M40S3).** `SettingSpec.place` puts each
  setting among the everyday ones (at most 12), on the platform cards or behind Advanced (the default).
  `registry.set_platform` changes one platform's part of the per-platform maps under a lock, all or nothing
  (`tests/unit/test_settings_api.py`).
- **INV-54 — A note is private until the operator makes it an idea (M41S1).** Note actions have the class
  `private`, which only the operator origin holds; `ideas.create` cannot name a note. No model is asked, and
  no event or log holds its text. A note's state follows from its ideas; the check and the idea's insert are
  one step, so one note never makes two ideas at once (`tests/unit/test_notes.py`).
- **INV-55 — A referral link is always named (v0.49.0).** A post of the *Referral links* category with a link
  carries `#ad` when the category says so; otherwise its words name the link, added by `render.say_referral`
  when the text does not. Review's `referral` check catches an edit that removed them
  (`tests/unit/test_categories.py`).
- **INV-56 — A question is asked by rule, once a day at most, and stays private (M41S2).** Code picks it and
  templates word it; no model is asked. At most one is open (a unique index), three skips in a row make it
  weekly, and its actions have the class `private`. An answer and closing its question are one step. No
  question event or log line holds its words (`tests/unit/test_questions.py`).
- **INV-57 — What the model adds to the operator's own words is marked (M41S3).** For a model's draft of an
  idea made from a note, the check `said` fails on a number, link or brand that the note and the idea lack; no
  step key, bulk or automatic approval takes such a draft. A chosen post language is checked in code. Review
  data holds the note's id, never its text (`tests/unit/test_said.py`).
- **INV-58 — The website's list is data, and a wrong one changes nothing (M42S1).** It is read only from the
  operator's own address, on a public host, without cookies. A list of another version, shape or without most
  known posts is refused as a whole; an entry whose link is off the site is left out. A post is never deleted,
  only marked gone. No model is asked and no event holds a title (`tests/unit/test_site.py`).
- **INV-59 — A shared post speaks in its writer's words (M42S2).** A passage must stand in the post word for
  word, checked on the server; quotes are never offered. A post that is not shareable is refused for every
  origin. Ideas with one post's link are one campaign, never two. While a post is off the site, no draft that
  links to it goes out, by hand either (`tests/unit/test_site_share.py`).
- **INV-60 — An article is private and never written over (M43S1).** Every saved text is kept; a save
  names the version it changes and is refused when another one came since. An agent gets an article only
  when it created it or the operator opened it; Chat and the model never do; no event or log holds a word
  of it. Publishing is INV-62's business. An exported file read back is the same article, and header
  fields that are not kept are named (`tests/unit/test_articles.py`).
- **INV-61 — An approval is for one file (M43S2).** The operator approves the newest version of an
  article, and only when nothing the site needs is missing. The approval holds that version and the
  hash of its file; any later save, archiving, or a file with another hash means there is none. Only
  `articles.approval.approved` gives an article to be written out. A rehearsal stays beside the
  database (`tests/unit/test_article_approval.py`).
- **INV-62 — An article is published once, or not (M43S3).** Only an approved file with the approved
  hash leaves the machine, in a branch that holds nothing else. It is merged only by its exact commit
  and only after the site's own check passed on it. Every step reads before it writes and is stored
  when reached, so a stop at any point never publishes twice; nothing is forced or overwritten.
  *Published* needs the file on the main branch and the text on the live page; otherwise it is parked
  for the operator (`tests/unit/test_article_publish.py`).
- **INV-63 — Live stays behind, and a shared server sees nothing (M44S1).** `live` counts only at the
  place where the operator saved it; a database under another `AUTONOMEDIA_PLACE` rehearses. After
  `move-out` the copy left behind cannot publish. With `AUTONOMEDIA_SOCKET` the app listens on no port,
  and refuses a socket folder others can open (`tests/unit/test_server_copy.py`,
  `scripts/checks/container_check.sh`).
- **INV-64 — The bot's inbox can only touch notes (M45S1).** `telegram/` keeps, corrects, drops and restores
  notes of one connected account and imports nothing that approves, publishes or changes a setting.
  Anyone else is ignored. Other people's words are stored apart and never become an idea or article. A
  message is kept once. No answer, event, log or error holds a word of a note or the token
  (`tests/unit/test_telegram.py`).
- **INV-65 — Ideas share the days (M47).** After a post, a recurring idea's next platform waits `STEP_PART` of the
  even step: its share of the interval (at most `FIRST_ROUND_DAYS` for a pair never shown) over its platforms that
  can post now. A local day takes the average number of recurring posts the queue needs, rounded up, and one more
  when the last 7 days fell `CATCH_UP_POSTS` short. A chosen interval does not grow on a platform with room
  (`ROOM_PART` of its cap). A one-shot idea spreads over `ONE_SHOT_DAYS` unless `ideas.right_away`. A set time, a manual publish
  and a pair near its longest gap wait for none of it. A pair never shown is overdue only when its longest gap
  has passed since its first approval (`tests/simulation/test_even_days.py`, `test_thirty_days.py`).
- **INV-66 — A text that stops in mid-sentence needs a look (v0.64.0).** `content/endings.py` knows only sure signs
  (three dots, a comma or dash, a word like "the" or "ve"), without a model. The `ending` check keeps such a text out of
  bulk and automatic approval and out of the reserve; the operator may approve it all the same. Approved texts get a
  warning and still post (`tests/unit/test_checks.py`).
- **INV-67 — An audience is the operator's, and gives a platform its own text (M49S1).** `audiences` (schema v35) only grows; the newest
  row of a platform counts, an empty one means none. `content/audiences.active()` is empty while no model writes. A platform in it leaves
  the shared text (`texts.peers`, `texts._groups`), and its refresh is written alone and never stored as a shared text. The prompt says
  that an audience is no source of facts. Agents may read audiences, not change them (`tests/unit/test_audiences.py`).
- **INV-68 — A move moves one post (M50).** After `POST /api/calendar/move` every post the page showed keeps its day and posting window,
  unless the moved one takes its place; those are named in `displaced`. `forecast.settle` keeps them by set times, and `undo` holds every time
  to put back. Leaving platforms that are off out of the forecast, and rows that cannot post, changes no pick
  (`tests/unit/test_calendar.py`, `tests/unit/test_forecast.py`).
- **INV-69 — The bot decides only as Review does, on what it showed (M45S4, M45S5).** `telegram/desk.py` sends the day's question, alerts and
  one text to approve at a time. A button approves exactly the drafts its message showed, through `review_steps.decide`, so a failed check
  or a newer version stops it. `telegram_approvals` is off by default and refused to agents. Other people's words are never sent, and no log
  holds a word of a text. What was sent is kept in `telegram_desk`, so a restart repeats nothing (`tests/unit/test_telegram_desk.py`).
- **INV-30 — Posting windows, no catch-up (P5.1, D5).** `core/windows.py` reads the
  `posting_windows` setting (default `09:00-11:00, 13:00-14:00, 18:00-20:00, 23:00-01:00`, local
  wall-clock times in `timezone`; a window may cross midnight; `any` means always open; daylight
  saving via `zoneinfo`). Outside every window each queue row waits (`outside the posting windows`,
  a timing reason) until the next window opens; a manual publish is not held to windows. A
  scheduler pass gap over twice the tick is a wake: it records `scheduler.woke` with the gap and the
  windows missed, publishes nothing that pass, and stamps `woke_at` so the next publish re-checks
  its session. Missed windows are never made up. **Irregular times** (`scheduler/timing.py`,
  `sched_spread_minutes`): a platform starts a seeded time into the window, and the global gap is a seeded
  amount longer; never for a set time, a pair within `RECURRING_LEAD_DAYS` of its longest gap, or a platform that
  is not `calm_day` (`tests/unit/test_timing.py`). `GET /api/schedule` and `/api/rail` carry
  `window` (`tests/unit/test_windows.py`).
- **INV-31 — Who posts next (P5.2, D4).** Among the rows caps, gaps and windows allow,
  `scheduler.rank_eligible()` puts overdue recurring pairs first (past their longest gap; never
  shown before all; most overdue first), then pairs at risk (within `RECURRING_LEAD_DAYS`, 3, of
  their gap; least `slack_days` left first), then turn-taking: the platform that posted longest ago,
  and inside it the day's seeded shuffle (`turn_seed` = local date and platform, a SHA-256 order
  of content ids). An at-risk pair also holds its link: the idea's other rows that the link window
  would let block it wait with "link held for <platform>" until it posts. Queue rows carry `rank`,
  `slack_days`, `overdue_days` (`"never shown"` for a pair that owes
  its first post) and `turn_seed`; each `scheduler.decision` event logs all three, so any choice
  can be reproduced (`tests/unit/test_priority.py`).
- **INV-32 — Thirty simulated days stay inside the rules (P5.3).** `just test-sim`
  (part of `just verify`) runs the real `run_tick` and wake rule on a simulated clock over 30
  days for a library shaped like today's (28 recurring ideas, 136 idea × platform pairs), with the
  laptop closed nightly, on six afternoons and for one whole day. When approvals keep up: no
  platform exceeds its cap in any rolling 24 hours, nothing posts outside a window, no text posts
  twice on a platform, every pair appears within 30 days and never goes 30 days without it, and
  every pair's next variant comes due inside its 30 days. When approvals stop, the recurring
  Overdue alert is raised. The repeat pool counts ideas per platform, not draft rows, and a
  recurring idea's cadence is capped at its longest gap less three days. Ids come from a seed, so
  every run is the same run; `SIM_ID_SEED=<n> just test-sim` replays another world
  (`tests/simulation/test_thirty_days.py`).
- **INV-33 — The forecast never touches the live database (P5.4).** `GET /api/forecast?days=`
  (1–14, default 7) copies the database with the SQLite backup API and, in a child process pointed
  only at that copy (it refuses any other path), steps a 15-minute simulated clock through the real
  `schedule_view` and `select_next`, recording each pick in the copy so caps, gaps, windows,
  spending and ranking advance; closed windows are skipped. It reports the scheduler mode,
  publishing switch, windows, timezone and its assumptions (the app runs throughout, sessions stay
  as now, no new approvals). The forecast is cached for two minutes (`?fresh=true` recomputes). CLI `forecast [--days N]
  [--json]`; the Calendar's week shows it (`tests/unit/test_forecast.py`).
- **INV-34 — Alerts are rules over current state (P5.5).** `alerts.RULES` is a closed registry
  (key, level, one-line summary, the page that fixes it, a pure `check(facts)`); `gather()` reads
  the schedule view, stats, session states, heartbeat and last backup events once, `evaluate()`
  runs every rule, errors first, and a rule that raises becomes an `alerts.rule_failed` alert
  instead of hiding the others. Nothing is stored: an alert clears when its condition does. Rules:
  halted, session_expired, scheduler_stale, backup_failed, safe_mode, recurring_overdue,
  recurring_due_unready (due within `RECURRING_LEAD_DAYS` with no approved fresh variant),
  runway_low (< 7 d); only publishing, unpaused platforms are watched, and per-idea rules report
  one alert per platform. The rail's `alerts` are these; its `incidents` are the last 24 h of
  warning/error events. `GET /api/alerts`; CLI `alerts [--json|--rules]`, exit 1 on an error
  (`tests/unit/test_alerts.py`).
- **INV-35 — Editing an idea never rewrites its drafts.** `PATCH /api/ideas/{id}` changes the
  topic and/or base content and records `idea.edited` with the changed fields; drafts keep their
  text and approvals. When the base content changed, it returns the platforms whose live draft came
  from the old text (`drafted`), and the page offers to redraft them through the rerender route,
  which continues each line and sends an approved draft back to review. `unknown_brands` names
  `{{brand:key}}` tokens no brand has; the idea is saved, the drafts would block
  (`tests/unit/test_idea_edit.py`).
- **INV-36 — Ideas name brands with tokens; typed handles are found, never rewritten silently.**
  `content/brand_usage.py` matches a typed `@mention` to a brand when, ignoring case, it equals the
  key, the display name without spaces, or a stored handle (with or without `@`, or the local part
  of `@user@instance`); e-mails, URL paths and hashtags are not mentions. `GET /api/brands/usage`
  reports per brand the ideas related to it (token or imported Mentions field) and the ideas typing
  it, plus mentions no brand matches (`untracked`). A missing handle is `N/A`, never a request: the
  brand is not tagged there. Ideas carry `typed_brands`. Only an operator action converts:
  `POST /api/ideas/{id}/brand-tokens` replaces matched mentions with tokens through `edit_idea`
  (INV-35: drafts kept, `drafted` returned for a redraft offer) (`tests/unit/test_brand_usage.py`).
- **INV-37 — Only official accounts are tagged.** The Brand Ledger is the only source of `@`: a
  stored draft may mention an account on a platform only if that handle is in the ledger for that
  platform (`content/mentions.py`). Every new draft is guarded after rendering: a mention naming a
  brand becomes its handle there, or its hashtag (its display name when the hashtag is already in
  the post); a mention no brand matches loses its `@`. The imported Mentions field is folded through
  the ledger per platform before the model sees it. The review check `mentions` fails, and the
  publish preflight refuses, a draft that still has a stray mention (`tests/unit/test_mentions.py`).
- **INV-38 — Research is grounded, click-only and read-only (Phase 7).** A run starts only from
  the operator (`POST /api/research/runs`, the CLI) and runs as the `research` job; the worker never
  plans one. Sources (`research/sources.py`, keys in `registry.RESEARCH_SOURCES`) are free public
  feeds read with GET and no sign-in; a failing source is a `research.source_failed` event and the
  run ends `partial`. Storage keeps titles, snippets, links and the source's signal, never article
  bodies. Duplicates (canonical URL, then a near-identical headline) point at the item they repeat.
  Every topic cites stored item ids; a topic citing an id the model was not given, or none, is
  dropped (`research/cluster.ground`). Brands and ideas are matched to topics in code, never by
  the model. Without the model, items are grouped in code by shared headline words. Nothing here
  drafts, approves or posts; **Use topic** only prefills a one-shot idea, which keeps
  `ideas.source_topic_id` (`tests/unit/test_research_pipeline.py`,
  `tests/unit/test_research_sources.py`, `tests/e2e/use_cases/test_topics.py`).
- **INV-39 — Official APIs where the platform offers one.** A platform in the `api_platforms`
  setting (Mastodon, Bluesky, Threads; X, LinkedIn, Facebook Pages via Buffer), and Farcaster,
  Nostr and Lens always (API-only: Neynar, signed events to relays, and the Lens API; no browser path), posts, checks its
  sign-in and reads back through its official API
  (`autonomedia/apis`), never a browser; its credentials are secrets in `.env` only. Its session
  is `uninitialized` until the credentials are set, `stale` until one API check, then green or
  expired like a browser session. Outcomes keep the publish vocabulary: a refusal (4xx) is
  `failed` and posted nothing; refused credentials are `needs_auth`; a server error or a lost
  answer after sending is `needs_review` (it may have posted). Mastodon posts carry an
  `Idempotency-Key` per attempt. Every API post is read back and its answer kept as JSON evidence
  (`tests/unit/test_apis.py`). A Threads post is a container published in a second call, so a
  refusal before the publish call posted nothing (`tests/unit/test_apis_threads.py`). X,
  LinkedIn and Facebook Pages may use Buffer's API as
  their official route (Buffer posts through each network's API): one `shareNow` post on the
  platform's Buffer channel, waited on until Buffer reports it `sent` with the network's post
  link; Buffer reporting `error` is `failed`, still `sending` after the wait is `needs_review`
  (`tests/unit/test_apis_buffer.py`). A Farcaster cast carries Neynar's `idem` key per attempt
  and is refused before sending when over 320 bytes; its signer must be `approved`, otherwise
  `needs_auth`. The signer is made once by `autonomedia-ideas farcaster-signer`, which reads the
  signing account's recovery phrase from a hidden prompt, refuses one that is not the custody key
  of the given fid, and stores nothing but prints the signer uuid
  (`tests/unit/test_apis_farcaster.py`). A Nostr note is a NIP-01 event signed (BIP-340) with
  `NOSTR_SECRET_KEY` and sent to every relay in `NOSTR_RELAYS`: published when at least one relay
  answers `OK true`; every relay refusing is `failed`; none reachable is `failed` (nothing was
  sent); sent but unconfirmed is `needs_review`. Events read back from relays are kept only when
  their signature verifies (`tests/unit/test_apis_nostr.py`). A Lens post is text-only metadata
  stored on Grove, then the `post` mutation on the session `autonomedia-ideas lens-login` made
  (the wallet signs once and nothing of it is stored; the refresh token renews the session). It
  needs the account's signless mode: a post Lens hands back for a wallet signature is
  `needs_auth` and sent nothing; a refusal or a failed transaction is `failed`; sent but not
  indexed within the wait is `needs_review`. The check is green only when the session is signless
  and sponsored (`tests/unit/test_apis_lens.py`).
- **INV-40 — Engagement is read, never acted on.** For every platform whose API credentials
  are set, the `engagement` job reads the numbers (likes, reposts, replies, quotes, views) of
  posts published within `engagement_window_days`, matched by `post_history.external_id` (or,
  for older Mastodon and Bluesky posts, the id in their link), and stores the newest reading per
  post; and it stores each reply, mention and quote once per platform and id in the inbox. A
  platform's first read stores the inbox it finds as read (the backlog); later reads add unread
  items. A failing read is recorded with its reason and never changes a session, halts publishing or
  retries early. Nothing is posted, liked or replied from ownwire; the inbox links to the item
  on its platform (`tests/unit/test_engagement.py`).
- **INV-19 — One session truth.** Whether a platform can be used is answered only by
  `core/sessions.session_state()`, from the newest verification (connect or a definite probe).
  The queue, Platforms page, rail, compose and publish read it; a refused probe blocks the
  platform until a reconnect, a stale one is checked before any publish, and no read path
  launches a browser (`tests/unit/test_sessions.py`).

## Runtime planes

- **Data plane** — one SQLite file (`runtime/autonomedia.db`, override `AUTONOMEDIA_DB_PATH`),
  owned by the `src/autonomedia/core/database/` package; idempotent migrations in `init_db`. Schema:
  `docs/DATA.md`.
- **Session plane** — one Chromium profile per platform under `runtime/browser_profiles/<slug>/`
  holding `session.json` (`handle`, `verified_at`, `viewport`, `user_agent`; no secrets). The
  stored `viewport`/`user_agent` record what connect used; launches do not reuse them (INV-21).
  `src/autonomedia/browser/session.py` is the reader.
- **Contents plane** — ideas, the `brands`/`brand_handles` ledger, per-platform drafts and
  their edits; the matrix behind `/api/contents`.
- **Publish plane** — one scheduler tick or operator-triggered run in
  `src/autonomedia/publish/`: gate, atomic claim, attempt row, one click, proof and finalize.
  `PUBLISH_PLATFORMS` defaults to Mastodon. All six handlers have a verified
  permalink shape; enable another platform only after one supervised real post.
- **UI plane** — the FastAPI app (`src/autonomedia/web/app.py`) serves `/api/*` and the rail.

## Non-goals

- Remote scheduling services, automatic retries after an unproven click, or a broker queue.
- Publishing to LinkedIn, X, Threads, Bluesky or Facebook Pages without first adding the
  platform to `PUBLISH_PLATFORMS` after a supervised real post.
- LLM rewriting in the compose path, presets, moderation calls (the `ai/` layer generates drafts
  once only).
- Multi-user operation, RBAC, remote database, broker, more than one running copy.
- Automatic handle detection from free text, profile-URL verification, or any network check when
  a brand is marked fresh: the ledger is operator-maintained.
- Analytics beyond reading back each published post's own numbers. `engagement/` reads the
  numbers per post (likes, replies, reposts and the like) and a replies inbox through the
  official APIs of platforms whose credentials are set, on a worker job; the Results and Inbox
  pages show them. There is no cross-post modelling, attribution or audience analytics, and
  nothing reads engagement through a browser.

## Pointers

`README.md` (product view) · `docs/FRAMEWORK.md` (stack rules) · `docs/DATA.md` (schema) ·
`docs/PLAYBOOK.md` (operator + failure modes) · `docs/WORKFLOW.md` (process) ·
`docs/ROADMAP.md` (phases).
