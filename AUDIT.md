# Darkwire codebase audit

- **Baseline commit:** `e51babc44b9acd940bedc944a143053e069c261b` (2026-12-19).
- **Scope:** `src/autonomedia` (about 23k lines of Python), `frontend/static`, `scripts/`, `tests/`.
- **Method:** a read-only audit: static metrics (AST function lengths, `vulture`), four focused read-throughs (data layer, scheduler and publish, external clients, web/CLI/frontend), and spot checks of the top findings against the source.
- **Status:** at the baseline, `just check` was green and `tests/unit` passed 1169 tests.
- **Line numbers** are as of the baseline commit.

How to read the checklist: **Impact** is H/M/L (how much it hurts correctness, safety or change cost today). **Effort** is S/M/L (S ≤ ½ day, M ≤ 2 days, L > 2 days). Items are ordered by impact ÷ effort, so cheap high-value items come first. ✔ means verified directly in source during the audit. Unmarked items come from the read-throughs and are re-checked before they are fixed.

---

## 1. Architecture (as built)

```
CLI (cli/main.py, run_manual.py) ─┐
Web UI (frontend/*.js) ── FastAPI (web/app.py, web/routers/*) ─┤
                                                                ├─► domain modules ─► core/database.py (one SQLite connection + RLock)
Lifespan tasks (web/app.py:50-94): scheduler.run_scheduler,    │      scheduler, publish/, reserve, review, rail, stats,
  backup.run_maintenance, worker.run_worker  ───────────────────┘      alerts, forecast, timeline, content/*, research/*, engagement/*
                                                                ├─► apis/* (Mastodon, Bluesky, Threads, Buffer→X/LinkedIn/FB, Farcaster, Nostr, Lens)
                                                                └─► browser/* + platforms/*/task_handler.py (Playwright composer/verify)
```

### Entry points (`pyproject.toml [project.scripts]`)
- `autonomedia` / `autonomedia-serve` run `web/main.py:main`. This starts uvicorn on 127.0.0.1:8000 and the lifespan. The scheduler, backups and the job worker all run on the same event loop.
- `autonomedia-scheduler` runs `scheduler.py:main`, the standalone scheduler behind an instance lock.
- `autonomedia-ideas` runs `cli/main.py`, which has about 35 argparse sub-commands.
- `python -m autonomedia.run_manual` runs the legacy create, approve and compose helpers used by the `justfile`.

### Main data flow
1. **Idea in.** Ideas arrive through `ingestion/csv_import.py`, the ideas router, or `run_manual create`.
2. **Draft.** `content/drafts.ensure_draft` turns the idea into a draft. The steps are: `resolve_brands_with_tags`, then `ai/freellmapi.rewrite_for_platform`, then `content/render.render_draft`, then mention guards. The result is stored as a `contents` row. Reserve variants come from `worker → reserve.plan/handle`.
3. **Approve.** The contents router, or `review.approve_passing`.
4. **Schedule.** `scheduler.run_scheduler` calls `run_tick` every pass. `run_tick` calls `schedule_view`, then `rank_eligible`, then `select_next`, then `publish.run_publish`.
5. **Publish.** `run_publish` calls `check_publish_ready`, then `sessions.ensure_live`, then `claim_content_for_publish`. From there it publishes either through the API (`apis.publish`, with Buffer for X/LinkedIn/FB) or through the browser (`_publish_one` → `_confirm_publish`). Both paths end in `finish_publish_attempt`.
6. **Engagement.** `worker → engagement/collect.sync → engagement/store`.
7. **Read models for the UI.** `rail.rail_payload`, `stats.collect`, `alerts.gather`, `forecast` and `timeline` all derive from `scheduler.schedule_view` plus `events`.

---

## 2. Ranked checklist

### A. Quick wins (high or medium impact, small effort)

- [x] **A1 ✔ (H/S) The "async" DB façade is synchronous.** *Done (step 6): `_to_async` awaits `asyncio.to_thread`; `get_pool` checks for an open connection again under the lock, so two first calls from threads cannot each open and migrate one. The characterization pin was updated to the new behaviour.*
  - **Where:** `core/database.py:2644` `_to_async` wraps sync calls in an `async def` without `to_thread`. Every `async_*` call blocks the shared event loop, so the scheduler, worker, backups and HTTP all stall.
  - **Made worse by:** the lock is held during VACUUM and retention gzip (`backup.run_maintenance`, `retention._archive_events:55-80`).
  - **Fix:** `asyncio.to_thread`. Measure p95 latency of `/api/rail` during a backup before and after.
- [ ] **A2 ✔ (H/S) Threads secrets go in query strings.**
  - **Where:** `apis/threads.py:123-147` and `_get` (~:193) send `client_secret` and `access_token` as GET params.
  - **Why it matters:** nothing lowers the `httpx` logger, which logs request URLs at INFO. Those URLs can end up in `storage/logs/autonomedia.jsonl` (check `core/logging.py:80` before fixing).
  - **Fix:** quiet `httpx`/`httpcore` to WARNING, and send the token in the `Authorization` header where the Graph API allows it.
- [ ] **A3 (H/S) Head-of-line block in the scheduler.**
  - **Where:** `schedule_view` does not check for an empty body, `UNRESOLVED_MARKER` or stray mentions. `check_publish_ready` does check them (`publish.py:251-266`).
  - **Effect:** `run_tick` ignores `rejected`/`skipped` outcomes. The same row wins every tick and blocks the queue, and only a warning is logged.
  - **Fix:** this changes behavior, so it is not part of the step 3 refactor. Raise it as a separate fix.
- [x] **A4 (H/S) `/api/health` blocks the event loop.** *Done (step 6): `checks/healthcheck.get_health_status` computes in a worker thread; the payload is unchanged.*
  - **Where:** it is `async def` but runs a sync `PRAGMA quick_check` (O(DB size)) plus file reads. Code is at `checks/healthcheck.py:21,64` and `web/routers/health.py:15`. The UI polls it every 60 s (`frontend/static/app.js:3051`) and shows only `version`.
- [ ] **A5 (M/S) SSRF and URL hygiene in research.**
  - `research_mastodon_instance` is free text placed into `https://{host}/…` (`research/sources.py:273-277`; `registry.py:615` only checks it is non-empty).
  - The fetch client follows redirects to any host (`research/fetch.py:132-136`).
  - `region` and `language` are not URL-encoded (`sources.py:173-178`).
  - Feed item URLs are not scheme-checked (`sources.py:132,154,266`).
  - The body size cap is applied after the whole body is read (`fetch.py:79-83`).
- [ ] **A6 (M/S) Errors before sending are reported as "may have posted".** Any `httpx.HTTPError` becomes `NEEDS_REVIEW` (`apis/__init__.py:287-292`), even before anything was sent (for example the Bluesky handle lookup or the Buffer channel lookup).
- [ ] **A7 (M/S) Unbounded input.** `IdeaCreate.topic` and `content` have no `max_length`, and `platforms` is not checked against the connectable set (`web/routers/ideas.py:54-56`). The `list_ideas` `limit` has no upper bound (`ideas.py:184`).
- [ ] **A8 (M/S) Settings reads swallow every `OperationalError`.** `read_settings`/`read_setting` (`database.py:1603,1617`) do this, including "database is locked", and silently fall back to defaults.
- [x] **A9 ✔ (M/S) Dead code to archive.** Each item below has no importer in src, tests or scripts. Move them to `_archive/`. *Done (step 3): all listed files and methods moved to `_archive/2026-12-19-refactor/`; `release_claim`, `mark_posted` and `posting_logs` kept, because they are part of the pinned database API or schema snapshot.*
  - **Whole files:**
    - `core/poller.py`
    - `core/storage/analysis_storage.py`
    - `core/utils/verification.py`
    - `ingestion/content_ingestor.py`
    - `platforms/mastodon/selectors.py`
    - `web/ui/dashboard/health.jsx` (React in a vanilla-JS app, and it reads the wrong keys)
  - **Functions in `core/platform/__init__.py`:** `compose`, `normalize_content`, `register_handler`, `get_supported_platforms`, `PLATFORM_CONSTRAINTS`, `get_platform_constraints`, `adapt_content_for_platform`.
  - **Handler methods:**
    - `get_rate_limit_status` (9 copies, plus the abstract one in `base.py:212`)
    - `x._get_random_ua_for_browser` (broken: `BrowserProvider.USER_AGENTS` does not exist)
    - `x.extract_hashtags`, `x.preserve_article_link`
    - `mastodon.extract_hashtags`, `mastodon.extract_article_link`
    - `linkedin._human_like_scroll`, `linkedin.extract_title`, `linkedin.extract_summary`, `linkedin.extract_tags`
    - `provider._human_delay`
    - `base._validate_session_health`
  - **Database:** the `release_claim` no-op and the `mark_posted` alias in `database.py`, and the `posting_logs` table in `INIT_SCHEMA`.
- [x] **A10 ✔ (M/S) `docs/skeletons/autonomedia_skeleton.md` is stale.** It describes the old asyncpg/Postgres tree (`src/database/client.py`, `posting_routine`, etc.). `AGENTS.md` tells agents to read it first, so it actively misleads them. *Done (step 4): `scripts/checks/skeleton.py` regenerates the skeleton from the code (`just skeleton`), and `just check` fails while it is stale. The old file is archived.*
- [ ] **A11 (M/S) Duplicated small helpers.** Each one has drifted slightly from the others. *Partly done (step 3): `core/timeutil.py` holds `parse_utc` (rail, alerts, sessions), `local_zone` (scheduler, stats) and `heartbeat_is_stale` (rail, alerts). The scheduler, stats and publish parsers differ slightly, so they stay as they are and are documented there. The JSON platforms parsing, rolling 24 h count and `DAILY_AFTER` copies are still open.*
  - Timestamp parsing ×5: `scheduler._parse_timestamp:118`, `rail._parse:40`, `alerts._parse:89`, `stats._parse:42`, `publish._age_seconds:189`.
  - Time-zone lookup ×2.
  - Heartbeat staleness ×2, with `PUBLISH_GRACE_SECONDS` defined twice.
  - Rolling 24 h count ×2.
  - JSON `platforms` parsing ×4.
  - `DAILY_AFTER`/`due()` in both `backup.py` and `retention.py`.
- [x] **A12 (M/S) Platform validation in about 8 routers, with mixed 404/422.** `compose.py:39`, `connections.py:74`, `ideas.py:280,361`, `contents.py:84,105,116`, `brands.py:89`, `first_post.py:19`, `schedule.py:28`. One dependency with one status code would replace them (keeping today's codes during the refactor). *Done (step 3): `web/validation.require_platform`; each router keeps its status code and message. `schedule.py`'s pydantic validator is unchanged.*
- [ ] **A13 (M/S) Duplicated frontend fetch helpers.** They appear in `app.js:2588`, `first_post.js:17`, `inbox.js:55`, `review.js:34`, `settings.js:221` and `topics.js:68`, plus about 20 inline `if (!response.ok) throw …` blocks. One `api.js` helper would replace them.
- [ ] **A14 (L/S) Redundant `async_init_db()` on every request.** It runs about 27 times across routers even though the lifespan already migrates. `events.record`/`events.recent` also re-run `init_db` on every call.
- [ ] **A15 (L/S) Small security hardening.**
  - Endpoints that launch Chromium are GETs (`/connections/health`, `/schedule?probe=true`).
  - Raw exception text is echoed in a 502 (`ideas.py:296`).
  - Token stores are written before `chmod 0600` (`threads.py:79`, `lens.py:211`).
  - `freellmapi_api_key` falls back to `OPENAI_API_KEY` while the base URL is a local gateway (`settings.py:331-342`).
  - `/docs` is enabled.
  - Binding to a non-loopback host only logs a warning.
- [ ] **A16 (L/S) `LIMIT`/`OFFSET` are interpolated and `offset` is not coerced to int.** See `database.py:571,1947`. Also, LIKE search does not escape `%` and `_`. No real injection was found: every f-string SQL uses constants or allowlisted names.
- [ ] **A17 (L/S) `checks/healthcheck.py:15` reads `.omp/work_ledger.json`.** That is dev-tooling state, so the value is meaningless in an installed copy.
- [ ] **A18 (L/S) Wrong platform name for Facebook.** `base.get_platform_name()` gives `facebookpages` for `FacebookPagesHandler`, so log and evidence names are wrong.

### B. Structural work (high impact, medium or large effort)

- [ ] **B1 ✔ (H/M) Missing rollback on the shared connection.**
  - **Where:** only `claim_content_for_publish` rolls back. A statement that fails half-way through a function leaves an implicit transaction open, and the next caller's `commit()` persists the partial writes.
  - **Affected:** `archive_idea`, `edit_idea`, `reject_content`, `remove_idea_platform`, `set_platform_publish_state`, `save_content`, `finish_publish_attempt`.
  - **Fix:** one `_tx()` context manager (lock + commit/rollback).
- [x] **B2 ✔ (H/L) `core/database.py` is 2,876 lines covering about 12 responsibilities.** The pieces: *Done (step 3): `core/database/` package with 12 table modules. `__init__` re-exports every name, so `from autonomedia.core.database import X` and `database.X` still work.*
  - DDL: 180-292
  - connection: 294-363
  - ideas: 366-1017
  - post history: 1020-1241
  - publish transaction: 1244-1463
  - pause, halt and flags: 1466-1595
  - settings: 1597-1642
  - connections: 1714-1774
  - contents: 1777-2226 and 2620-2637
  - schedule snapshot: 2229-2318
  - brands: 2321-2617
  - async façade: 2640-2707
  - legacy migration: 2710-2876

  Other modules (events, jobs, retention, backup, first_post, reserve, stats, review) reach into the private `_db_lock`/`get_pool()` and run their own SQL. The content column list is copy-pasted 9 times.
- [x] **B3 ✔ (H/M) `scheduler._schedule_view` is 285 lines.** It mixes DB reads, the eligibility rules and UI presentation. `check_publish_ready` rebuilds the whole view to find one row (`publish.py:274`). The suggested split is `gather_facts()` (I/O), then a pure `evaluate_row()`, then `present_row()`/`summarize()`. *Done (step 3): `scheduler/view.py` is now `_gather_facts`, then `_evaluate_row`, `_present_row` and `_summarize`, each 93 lines or fewer, with the golden snapshot unchanged. `check_publish_ready` still builds the full view (performance item, step 6).*
- [ ] **B4 (H/M) Cyclic and fan-in coupling around `scheduler`.** `publish` imports `scheduler`, and `scheduler` lazily imports `publish` (`scheduler.py:755`). `stats`, `alerts`, `lifecycle` and `rail` all depend on `scheduler.schedule_view`. Platform lists live in about 6 places: `core/config/platforms.PLATFORM_META`, `apis.clients()`, `core/platform._get_handlers`, `scheduler.HANDLERS`, `publish.PUBLISHABLE_PLATFORMS`, and `freellmapi._PLATFORM_STYLE`/`buffer.SERVICES`. *Partly done (step 3): `scheduler` is a package (`modes`, `pacing`, `ranking`, `view`, `tick`, `loop`, `compose`). The lazy `tick` → `publish` and `publish.preflight` → `scheduler` cycle remains, as do the duplicate platform lists.*
- [ ] **B5 (M/M) "Latest draft" is computed 4 ways.** `_newest_live` (`database.py:1784`) respects `replaces`. `latest_content` (2015), `set_platform_publish_state` (953) and `approve_latest_contents_for_idea` (2140) do not, and the bulk approve path may approve a rejected or superseded row. This is a likely correctness bug, and fixing it changes behavior, so it is pinned as-is in step 2 and fixed separately.
- [ ] **B6 (M/M) Mixed timestamp formats in the same columns.** `CURRENT_TIMESTAMP` and `isoformat()` are both written to `contents.approved_at` and `ideas.approved_at`. This forces `julianday()` comparisons that indexes can't serve (`schedule_snapshot`, `database.py:2304`).
- [x] **B7 (M/M) `cli/main.py` is 1,176 lines, and `build_parser` alone is 319 lines.** Split it into `cli/commands/<area>.py`, each with its own `register(subparsers)`. Move the interactive Farcaster and Lens sign-in (`:404-563`) out. *Done (step 3): `cli/commands/<area>.py`, with one `add_<command>` per command; `cli/main.py` lists `COMMANDS` in the original order. `--help` output is byte-identical (checked against the archived module).*
- [ ] **B8 (M/M) Duplicated API-client plumbing.** *Partly done (step 3): `apis/token_store.py` (one private JSON token file for Threads and Lens, plus `chunked`); batch sizes are named constants. The GraphQL call, poll loops, auth headers and `missing()` checks still differ per client and are open.*
  - GraphQL call plus error mapping: `buffer.call:110`, `lens.gql:244`.
  - Token store: `threads.py:67`, `lens.py:199`.
  - Poll-until loops ×4.
  - Auth headers and `missing()` env checks in every module.
  - Chunking ×3.

  A small `apis/_http.py` helper module would remove most of it.
- [ ] **B9 (M/L) `frontend/static/app.js` is 3,330 lines with 111 functions.** It is a god module. Split it per section (ideas, contents, scheduler, platforms, brands). `activity.js:102` monkey-patches `window.fetch`. *Partly done (step 3): `app.js` is a 195-line entry plus `status`, `platforms`, `views`, `shared`, `ideas`, `contents`, `scheduler`, `composer_check` and `brands` modules. `ideas.js` is still about 1,000 lines. A13's shared fetch helper and the `activity.js` fetch patch are open.*
- [ ] **B10 (M/M) Error-handling gaps in the flows.**
  - `_confirm_publish:454` treats any exception as "composer present".
  - The tick catch-all (`scheduler.py:832`) records no event.
  - `generate_drafts` catches only `RewriteError`/`ValueError` and writes no event.
  - `engagement.sync` and `threads.keep_fresh` can raise despite their "never raises" docstrings.
  - One bad id aborts a whole metrics batch.

### C. Performance hotspots

- [x] **C1 (M/S) Repeated heavy work on every 20 s rail poll.** `rail_payload` builds `schedule_view` and then a second `schedule_snapshot`. `stats.collect` builds another view and runs 3 scans of `events.recent(100_000)`. Cache for a few seconds, or compute once per request. *Done (step 6): the real cost was C5's query (below): `rail_payload` went from 875 ms to 80 ms. It still builds the view twice, which is now about 20 ms each, so caching is not worth it.*
- [ ] **C2 (M/S) `/api/ideas` is polled every 2 s while a publish runs.** It recomputes every idea with `decorate_draft` + `typed_brands` on the event loop (`ideas.py:212-232`). Poll the single publish status instead.
- [ ] **C3 (M/S) N+1 queries.** *Partly done (step 6): `review.queue` dropped from 366 ms to 98 ms through C5. The per-draft `_last_published`/`draft_checks` queries (about 45 ms) remain.*
  - `review.queue:38` (3 queries per draft plus a full view)
  - `reserve._still_short:155` (reruns `needs()` per job)
  - `mark_stale_attempts` (2 SELECTs per row)
  - `sessions.record_probes` (3 transactions per platform)
  - `first_post.all_checklists` (about 8 queries per platform)
- [ ] **C4 (M/S) Sequential awaits that could be gathered** (with a semaphore): Mastodon, Threads and Bluesky metrics/inbox per id. Buffer `channel()` is uncached and costs 2+ GraphQL calls per publish, metrics read or inbox read.
- [x] **C5 (M/M) `schedule_snapshot` uses 6 correlated subqueries per approved row.** `list_contents` scans everything before `LIMIT`. The newest-spec sort uses `CAST(SUBSTR(spec_id,2) AS INTEGER)`, which no index can serve. *Done (step 6): two correlated `MAX(last_posted_at)` subqueries in `schedule_snapshot` used `ix_post_history_pacing(status, ...)` and scanned every published row per approved draft. `INDEXED BY` now pins them to the existing `ix_post_history_content` and `ix_post_history_pair`, with no schema change. The snapshot dropped from 274 ms to 9 ms on 900 drafts and 3,000 publishes, with identical rows (647 of 647). `list_contents` (10 ms) and the spec-number sort are left alone.*
- [ ] **C6 (L/S) Possibly missing indexes:** `post_history(platform, status)` and `events(kind, id)`.
- [ ] **C7 (L/S) `process_idea` sleeps 1 s per platform** (`scheduler.py:986`). A new `AsyncOpenAI` client is built per call. `_profile_locks` grows without bound.

### D. Tests and tooling

- [x] **D1 (H/M) Characterization gaps.** Step 2 pinned these in `tests/unit/test_characterization.py`, with golden files in `tests/fixtures/characterization/`:
  - the `schedule_view` and `rail_payload` payloads;
  - the `review.queue` order;
  - the rank order;
  - `run_tick` on a rejected publish (A3) and the three-failures halt;
  - the bulk approval of a rejected draft (B5);
  - the timestamp formats (B6);
  - the inline async façade (A1);
  - `generate_drafts` on an unexpected error (B10);
  - the HTTP routes, CLI commands and options, and the `core.database` public API.

  Still open: `_confirm_publish` path order and the `_publish_one` outcome mapping, which need a fake Playwright page. Pin them before splitting `publish/publish.py`.
- [x] **D2 (M/S) Gaps in mypy coverage.** These are outside `[tool.mypy].files`: `browser/*`, `platforms/*`, `content/{drafts,render,generate,brands}`, `publish/`, `ai/`, `ingestion/`, `core/platform/`, `core/logging.py`, `checks/`. *Done (step 4): `[tool.mypy] files = ["src/autonomedia/"]`; the remaining 25 strict errors were fixed (provider, base handler, LinkedIn handler, registry, freellmapi messages).*
- [x] **D3 (L/S) Tooling.** There is no single `just test`, `just lint`, `just typecheck` or `just fmt` (only `check` and `verify`). Ruff does not enforce the `B` (bugbear) or `SIM` rules. *Done (step 4): `just test`, `just lint` (no fixes), `just typecheck`, `just fmt` / `fmt-check`. `check` = lint + fmt-check + typecheck + skeleton check. Ruff `B`/`SIM` rules are still not enabled.*
- [ ] **D4 (L/S) Test runs are disk-hungry.** A full `just verify` failed once on this machine with ENOSPC (the disk had less than 3 GB free). If that turns out to be the e2e or forecast temp copies, document the free-space need or clean up temp DBs.

---

## 3. What's fine (checked, no action)
- **No SQL injection found.** Every f-string SQL interpolates constants or allowlisted identifiers.
- **No XSS sinks.** The frontend renders with `createElement`/`textContent`, and `innerHTML` is only used to clear (`''`).
- **The request guard** (`web/guard.py`) enforces a Host allowlist, a Sec-Fetch/Origin check and loopback binding by default.
- **Evidence serving** (`compose.py:158-175`) is path-traversal safe.
- **Secrets** are read only from env (home `~/.env` is limited to documented names) and kept out of the DB and `registry.describe()`. XML is parsed with `defusedxml`. Every httpx, OpenAI, websocket and Playwright call has a timeout.

## 4. Progress log
- **Step 1 (audit):** this file.
- **Step 2 (safety net):** 15 characterization tests in `tests/unit/test_characterization.py`. They pass, and the full `just verify` is green: ruff and mypy are clean, plus 1184 unit, 2 simulation, 19 integration and 41 e2e tests pass.
  - Run them alone with `uv run python -m pytest tests/unit/test_characterization.py`.
  - Regenerate the golden files after an intended change with `CHARACTERIZATION_UPDATE=1`.
  - Entity ids are made deterministic inside these tests only (patched `uuid4`), because the day's seeded shuffle tie-breaks on ids.
- **Step 7 (final review):** two independent reviewers read the full diff since `e51babc`. One covered the Python source; the other covered the frontend split, tests, docs and tooling. Between them they compared every split function's syntax tree to the original, checked parser equivalence action by action, scanned JS identifiers against the original `app.js`, and counted test assertions.
  - **Fixed:**
    1. **`/api/health` could report the database as failed or unknown when two health checks overlapped.** This was introduced in step 6, when the check moved to a worker thread. Two checks shared the connection's cached `quick_check` cursor; the reviewer reproduced it with 400 concurrent calls. `_quick_check` now holds `_db_lock`. New test: `test_overlapping_health_checks_all_read_ok` fails 3/3 without the fix.
    2. **Rail refresh race (found in step 6).** `refreshRail()` now runs one follow-up request after a poll already in flight. New test: `test_a_refresh_during_a_poll_still_shows_the_new_state` fails 3/3 against the old `rail.js` and passes with the fix.
    3. **Stale docs since step 6:** `AGENTS.md`, `docs/ARCHITECTURE.md` and `core/database/README.md` still said the async wrappers run inline. `docs/arch/README.md` still pointed at `core/database.py`. `scripts/README.md` now lists `skeleton.py` and `bench_hot_paths.py`.
    4. **`just verify` never ran `tests/ai`** (12 tests), although the docs said it ran everything `just test` does. It runs them now.
    5. **The async characterization test** now also checks that every exported `async_*` is built by `_to_async`.
    6. **The git index held half of every split:** the `git mv` moves were staged while their replacements were untracked. A commit of only what was staged would have broken the package. All of it is unstaged now; nothing is staged.
  - **Checked and fine:**
    - The splits have no behaviour drift beyond the intended changes.
    - The `_schedule_view` rewrite keeps the same reason order and `next_eligible` chain.
    - `INDEXED BY` is safe: migrations always reach v8 first.
    - Moving the async wrappers to a thread cannot deadlock: no async code holds `_db_lock`.
    - The frontend split is identifier-complete, has no cross-module writes, and keeps the boot order.
    - No assertion was weakened, and every moved patch targets where its name is looked up.
    - Every `just` recipe and env name the docs cite exists.
    - No TODO, FIXME or debug output was added.
  - **Departures from `AGENTS.md`, reported rather than hidden:**
    1. I wrote two existing files whole instead of editing them: `src/autonomedia/core/__init__.py` (the old content is archived) and `src/autonomedia/platforms/__init__.py`. Both held only re-exports or getters of archived code.
    2. `ruff format` reformatted 31 files that were already unformatted at the baseline (layout only).
    3. A stray `git add -N .` marked untracked files intent-to-add; it was reverted the same minute.
    4. Nothing was committed.
- **Step 6 (efficiency):** measured with the new `just bench` (`scripts/checks/bench_hot_paths.py`). It seeds a throwaway database, never the operator's, with 300 ideas, 900 drafts, 3,000 publishes and 40,000 events spread over a year, and reports the median of 5 runs.

  | Path (polled) | Before | After |
  |---|---:|---:|
  | `rail_payload` (every 20 s) | 875 ms | 80 ms |
  | `schedule_view` (every tick) | 285 ms | 21 ms |
  | `stats.collect(30 d)` | 297 ms | 30 ms |
  | `review.queue` | 366 ms | 98 ms |
  | `list_contents` | 11 ms | 11 ms |
  | `events.latest` (every tick) | 12 ms | 12 ms |

  1. **Snapshot query (C5):** pinned the two MAX subqueries to their indexes. One change, the largest win.
  2. **Async storage wrappers (A1):** now run in a worker thread, and the first connection open is race-free. Before, every `async_*` call ran SQLite on the event loop shared with the scheduler and worker, and waited on `_db_lock` while a backup held it.
  3. **`/api/health` (A4)** computes in a thread, and **`/api/connections`** builds its per-platform session rows in a thread. Both are polled every 60 s.
  4. **Not changed, by measurement or because it would change behaviour:**
     - `events.latest`: 12 ms; an index on `(kind, id)` would need a migration.
     - The per-draft review queries.
     - `run_tick`'s sync view: 20 ms per tick now.
     - Buffer `channel()` caching: it would change when a channel change is noticed.
     - Dependencies: all 12 are imported and needed.
- **Found in step 6, fixed in step 7:** `frontend/static/rail.js` `refreshRail()` returns the poll already in flight instead of starting a new one, so a refresh right after a halt can render the state from before the halt. This is the cause of the flaky `test_live_panel` halt tests.
- **Step 5 (documentation):**
  - **Docstrings:** 269 public modules, classes, functions and methods had none. Each now has one (Google style: purpose, Args, Returns, Raises, and an example where it helps), written from the code. The files that only got docstrings have the same syntax tree as the baseline once docstrings are stripped. Route docstrings now also appear as endpoint descriptions in `/docs`.
  - **`docs/ARCHITECTURE.md`** (new): components with a Mermaid diagram, the idea-to-post sequence with a second Mermaid diagram, the key decisions with the reason for each (linked to the SPEC invariants), and where to change what.
  - **`README.md`:** adds a scripts table, an environment-variable reference grouped as in `.env.example`, the current project structure and the development commands. Two errors in the old architecture sketch are fixed: the job worker runs reserve drafts, research and engagement (not publishing), and the API list now includes Farcaster, Nostr and Lens.
  - **Stale paths fixed:** `docs/SPEC.md` INV-1 and `docs/PLAYBOOK.md` pointed at `publish/publish.py`.
  - **Known stale text left alone:** `docs/SPEC.md` still says credentials are profile-only (INV-2) and lists "analytics on published performance" as a non-goal. Both predate the API clients and the engagement features, and both are spec decisions for you to rewrite, not a doc fix.
- **Step 4 (agent-friendly):**
  - **`AGENTS.md`:** edited in place, no `CLAUDE.md` as you chose. It now covers purpose, an accurate architecture map, commands, conventions, gotchas and don't-touch areas, and the stale `search_code` / `generate_skeletons()` references are replaced by `just skeleton`.
  - **Folder READMEs:** 16 short `README.md` files, in `src/autonomedia/` and each major subfolder, plus `frontend/`, `tests/` and `scripts/`.
  - **Strict mypy:** now covers the whole package.
  - **Single commands:** test, lint, typecheck and fmt.
  - **Named constants:** the LLM timeouts, temperatures and token floors; the API page and batch sizes; the Nostr relay limits; the Farcaster cache; the X composer wait; the compose pause; and the default Mastodon host (`core/config/platforms.DEFAULT_MASTODON_INSTANCE`, used by the registry and research).
  - **Explicit config:** the X and Mastodon handlers' dead `hasattr(settings, ...)` fallbacks now read the setting directly.
  - **Archived:** the unused `platforms.get_linkedin_handler` / `get_x_handler`.
  - **Formatting:** `ruff format` reformatted 31 files that were already unformatted at the baseline (layout only, no code change). They are listed in the step 4 report, so they can be committed separately.
- **Step 3 (refactor):** approved and done, one module at a time, with tests run after each. No behaviour change was intended, and the characterization goldens, the CLI `--help` text and the HTTP route list are unchanged.
  1. **Dead code:** archived to `_archive/2026-12-19-refactor/` (A9).
  2. **Time helpers:** `core/timeutil.py` (A11, part).
  3. **Database:** `core/database.py` became the `core/database/` package (B2). The old module is kept as `_archive/.../database_before_split.py`.
  4. **Scheduler:** `scheduler.py` became the `scheduler/` package, and `_schedule_view` is split (B3, B4 part). `python -m autonomedia.scheduler` still works through `scheduler/__main__.py`.
  5. **Publish:** `publish/publish.py` became `errors`, `permalinks`, `preflight`, `browser_flow` and `run`. The 19 integration tests that drive the real browser publish paths pass.
  6. **CLI:** `cli/main.py` became `cli/commands/<area>.py` plus a thin `cli/main.py` (B7).
  7. **Web:** `web/validation.py` (A12).
  8. **API clients:** `apis/token_store.py` (B8, part).
  9. **Frontend:** `app.js` is split into section modules (B9, part). A new e2e test, `test_no_page_errors.py`, fails on any uncaught script error while it opens every section. It was checked by removing a real import.
- **Tests that patched module internals** now patch the submodule where the name is looked up (for example `scheduler.loop._pause`, `publish.browser_flow.CONFIRM_TIMEOUT_SECONDS`, `cli.commands.platforms.check_all`, `database.brands.datetime`). No assertion changed. `test_async_routes.py` lists `require_platform` as a pure helper, and `test_rail.py` reads the grace constant from `core.timeutil`.
- **Moved to mypy's file list:** `core/database/`, `scheduler/`, `publish/`, `cli/`, `core/timeutil.py`, `web/validation.py`.
- **Mutmut:** `[tool.mutmut] only_mutate` now points at `src/autonomedia/core/database/*.py`. This is unverified, because `just mutate` was not run.
- **Seen once and not reproduced:** `tests/e2e/use_cases/test_live_panel.py::test_live_panel_refreshes_after_a_halt` failed in one of about 10 runs, then passed 8 times in a row. It drives `rail.js`, which step 3 did not change, so it looks like a pre-existing race between the 20 s rail poll and the forced refresh. It is not fixed.
- **Open from step 3:** the shared frontend fetch helper (A13); splitting `ideas.js`; the remaining duplicate helpers (A11); and the remaining API-client plumbing (B8). The functions over 50 lines (`check_publish_ready` 93, `run_publish` 92, `rail_payload`, `stats.collect`) are not split yet.

## 5. What's left (after step 7)

These change behaviour, so each needs your go-ahead as its own fix. The
characterization tests pin today's behaviour for A3, B5 and B6.

1. **Highest value:**
   - **B1:** roll back a failed write instead of leaving it for the next commit.
   - **A3:** make the scheduler skip, not block on, a draft its own preflight rejects.
   - **A2:** keep Threads tokens out of URLs and logs.
   - **B5:** bulk approve can approve a rejected or superseded draft.
2. **Security:**
   - **A5:** SSRF and URL checks in research.
   - **A7:** input bounds.
   - **A15:** small hardening items.
   - **A16:** bind `LIMIT`/`OFFSET` as parameters.
3. **Correctness:**
   - **A6:** say "nothing sent" for pre-send API errors.
   - **A8:** stop settings reads from swallowing lock errors.
   - **B6:** one timestamp format.
   - **B10:** error-handling gaps.
   - **A18:** the Facebook platform name.
4. **Structure:**
   - **B4:** the `publish` ↔ `scheduler` cycle and the duplicate platform lists.
   - **B8:** the rest of the API-client plumbing.
   - **B9:** split `ideas.js` (about 1,000 lines).
   - **A11, A13:** shared helpers, including the frontend fetch helper.
   - **A14, A17:** cleanups.
5. **Performance (measured as small now):** C2, C3, C4, C6, C7.
6. **Docs:** SPEC INV-2 and the "analytics" non-goal are out of date (see step 5).
