# AUTONOMEDIA — AGENTS.md

> Extends default AGENTS.md. Safety protocols and tool rules inherited.

> **Only setting ownwire up, or using it?** This file is for changing its code. Read
> [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md) instead, and change no file of the repository.

## IDENTITY

Local-first autonomous publishing runtime. Deterministic. Modular. Browser-first. Async-native.

ownwire (package `autonomedia`) is the operator's personal social publishing
tool. Ideas become a short and a long text, stored as one draft per platform. The operator approves drafts,
and the scheduler publishes at most one approved draft per tick. It publishes
to 9 platforms:

- Mastodon, Bluesky and Threads through their own APIs;
- X, LinkedIn and Facebook Pages through Buffer, or through the browser when
  not switched to the API;
- Farcaster (Neynar), Nostr (relays) and Lens (GraphQL), through their APIs only.

The stack is Python 3.12, uv, FastAPI, SQLite (WAL), Playwright, and a
vanilla-JS ES-module frontend.

## NAVIGATION

- You already possess the complete directory structure in your system instructions.
- NEVER run `ls -R`, `find .`, or any unbounded directory listing commands.
- Use a bounded search (`rg`, your search tool) for file lookup.
- Prefer `skeletons → full file`. Always read `./docs/skeletons/autonomedia_skeleton.md` first
  (every module's purpose line and signatures), then the folder `README.md`.
- Call `read` or `bash` before any `write` or `edit`.
- NEVER use `write` on existing files. Use `edit` instead.
- Run `just skeleton` after adding, moving or renaming code; `just check` fails
  while the skeleton is out of date.
- Load full file only when skeleton is insufficient.
- Diagrams live in `docs/diagrams/` (Archify JSON plus compiled HTML). When a
  milestone changes the module map or the publish flow, regenerate the matching
  diagram with the archify skill (see `docs/diagrams/README.md`).

## FILE PLACEMENT

| Type                                 | Location                            |
| ------------------------------------ | ----------------------------------- |
| DB migrations / seeders / updates    | `scripts/db/`                       |
| Diagnostics / status / health checks | `scripts/checks/`                   |
| Never in project root                | utility scripts, migrations, checks |

## DOMAIN CONSTRAINTS

- Package manager: `uv` only. No `pip`, no `poetry`.
- Browser: Playwright only. Accessibility-first selectors (`get_by_role` preferred).
- Every task must produce: logs, screenshot, post verification, structured result. No silent failures.
- Modules (provider, scheduler, analytics, browser backend, queue) are independently replaceable.
- System must be operable without AI rewrites.

## AI POLICY

**Permitted:** rewrite generation, shortening, tone adaptation, CTA optimization, analytics summarization, operator-triggered topic clustering and summarization of fetched sources (citing item ids; brands matched in code), alt-text drafts for images the operator attached (the operator saves them), shaping an article from the operator's own notes or text, adding no fact, number or name (an agent does it, the operator approves; amended 2026-12-25).
**Prohibited:** runtime orchestration, queue management, browser state control, recursive planning.
**Proposals (amended 2026-12-20):** AI may propose operator actions; code executes them only after the operator confirms. A proposal names one typed action and its input; the model never executes it, and the system stays fully operable with AI off.

## ARCHITECTURE MAP

```
~/devcode/autonomedia/
├── docs/
│   ├── ROADMAP.md       # Vision
│   ├── SPEC.md          # Functional requirements
│   ├── FRAMEWORK.md     # Design principles & stack rules
│   ├── DATA.md          # DB schema & storage
│   ├── PLAYBOOK.md      # Operator guide & failure modes
│   ├── BRAND.md         # Name (ownwire), tagline, voice, look, rename guide: read before any user-facing text
│   ├── CHANGELOG.md     # Version history
│   ├── WORKFLOW.md      # Operational cadence
│   ├── state.json       # Active lifecycle state
│   ├── milestones/      # Milestone objectives
│   ├── specs/           # Active technical specs
│   ├── verifications/   # Quality gates & test plans
│   └── archive/         # Milestone closure records
├── runtime/       # Async/queue flow
│   ├── browser_profiles
│   ├── sessions
│   └── tmp
├── scripts/
│   ├── checks/          # Diagnostics & platform verifications
│   └── db/              # One-off data scripts (schema migrations: src/autonomedia/core/migrations.py)
├── frontend/            # Dashboard: public/index.html + ES modules in static/ (entry app.js)
├── src/autonomedia/     # Application code (each folder has a README.md)
│   ├── core/            # database/ (SQLite, split by table), config/, events, jobs,
│   │                    #   sessions, migrations, backup, retention, platform/ (handler base)
│   ├── scheduler/       # view (gates per draft), ranking, tick, loop, compose
│   ├── publish/         # preflight → claim → API or browser_flow → finish
│   ├── apis/            # official-API clients, one per platform (+ Buffer, Blossom image host)
│   ├── platforms/       # Playwright composer handlers (never submit)
│   ├── browser/         # profiles, session.json, connect, liveness probes
│   ├── content/         # drafts, deterministic render, brand tokens, mention rules,
│   │                    #   what a draft says and the operator did not (said.py)
│   ├── ai/freellmapi/   # the only AI call site (rewrites, clustering); off in tests
│   ├── research/        # hot topics, operator-triggered only
│   ├── engagement/      # numbers per post + replies inbox
│   ├── actions/         # typed actions + permission classes; every front end goes through them
│   ├── mcp_server/      # autonomedia-mcp: local stdio MCP server over the actions (agent origin)
│   ├── connect/         # connect flows: wallet signing, OAuth; stored credentials (M28)
│   ├── observe/         # own-post history, rules → suggestion cards, weekly job (M29)
│   ├── progress/        # setup quest line, quests, read-only scorecard (M29S2)
│   ├── chat/            # chat panel: answers from reads, changes as confirmed proposals (M30)
│   ├── media/           # images: ingest (EXIF stripped), fit per platform, alt text, holds (M32)
│   ├── web/             # FastAPI app, guard, routers (/api/...)
│   ├── cli/             # autonomedia-ideas: commands/<area>.py + main.py
│   ├── questions/       # one question a day: rules, templates, job; no model (M41S2)
│   ├── articles/        # texts for the operator's website: fields, the Markdown file, checks, approval, rehearsal, publishing (M43)
│   ├── telegram/        # the operator's own bot: what they send becomes a note; it asks, tells, and approves as Review does (M45)
│   ├── site/            # the operator's website: its posts, read as data, and sharing them (M42)
│   ├── frequency.py     # posts a week asked against the caps, slower proposals (M35)
│   ├── review_steps.py  # review one idea at a time: steps, decide, undo (M36)
│   ├── campaigns.py     # ideas on one topic: offers to join, members (M38)
│   ├── library.py       # one change to several ideas (M38S2)
│   ├── service.py       # setup, start, stop, status of this copy (docs/AGENT_GUIDE.md)
│   ├── quick.py         # a pasted text read into a new idea, no model (M39S1)
│   ├── writing.py       # a new idea's drafts, written by a background job (M39S1)
│   ├── today.py         # what needs the operator, next and last posts (M37S1)
│   ├── refresh.py       # one refreshed text shortly before an idea returns (M36S3)
│   ├── calendar.py      # the week by posting window, posts at a set time (M40S1)
│   ├── history.py       # what happened, in plain words (M40S2)
│   ├── results.py       # which posts, ideas and platforms worked (M40S2)
│   └── rail.py, stats.py, alerts.py, timeline.py, forecast.py, review.py,
│       reserve.py, worker.py   # read models, queues, the job worker
├── tests/               # unit, ai, simulation, integration, e2e (see tests/README.md)
├── plans/               # Frozen plan records
├── storage/             # Persistent outputs (logs, screenshots, exports)
└── _archive/            # Frozen historical artifacts (never imported)
```

## COMMANDS

| Task | Command |
| --- | --- |
| Install / sync | `uv sync` then `uv run playwright install chromium` |
| Run (dashboard + scheduler) | `just start` → http://127.0.0.1:8000 |
| Preview (sample data, pretend world, port 8010) | `just preview`, `just preview fresh`, `just preview FILE` |
| Scheduler only | `just run-scheduler` |
| CLI | `uv run autonomedia-ideas --help` |
| Agent surface | `uv run autonomedia-ideas actions --json`, then `do <action> --agent` (see `docs/AGENT_GUIDE.md`) |
| MCP server | `uv run autonomedia-mcp` (stdio; clients start it, see `docs/AGENT_GUIDE.md`) |
| Tests (fast) | `just test` (unit + ai) |
| Lint | `just lint` (no fixes) |
| Typecheck | `just typecheck` (strict mypy over all of `src/autonomedia/`) |
| Format | `just fmt` (`just fmt-check` to verify only) |
| Code map | `just skeleton` |
| Server container | `just container-check` (needs Docker) |
| Full gate | `just verify`: lint, format, mypy, skeleton, collect, unit, 30-day simulation, integration, e2e |

There is no build step: the package installs editable through `uv sync`, and
the frontend is served as-is.

## CONVENTIONS

- **Storage:** all SQL lives in `core/database/` (one module per table). Import
  through `autonomedia.core.database`. A public function takes `_db_lock`, runs
  its SQL and commits.
- **Async code:** never touch SQLite on the event loop, in routes or anywhere
  else (the scheduler, publish, sessions, engagement, research). Use an
  `async_*` wrapper, `asyncio.to_thread` (one hop for a block of sync work), or
  a plain `def` route. An autouse fixture in `tests/conftest.py` fails any test
  in which project async code takes `_db_lock` on the loop; the CLI is exempt.
  Settings reads are safe there: saved settings are cached
  (`core/database/settings_store.py`).
- **Event kinds:** register every kind in `core/events.KINDS` before you record it.
- **Schema changes:** a new numbered migration in `core/migrations.py`, plus a
  snapshot in `tests/fixtures/schema/`.
- **Settings:** declare them in `core/config/registry.py` (saved > env > default).
  Secrets stay env-only and never go through the registry.
- **Adding a platform:** follow "Extending to a new platform" in
  `docs/PLATFORM_ABSTRACTION.md`. The platform list is `PLATFORM_META` in
  `core/config/platforms.py`; the handler map is `handler_classes()` in
  `core/platform/__init__.py`. Per-platform data still needs an entry in
  `apis/__init__.clients()`, `content/render._LIMIT_KEYS` and
  `ai/freellmapi._PLATFORM_STYLE` (and Buffer's `SERVICES` for a Buffer
  platform); `tests/unit/test_platform_lists.py` fails until all agree.
- **Tests that patch:** patch a function where it is looked up (for example
  `scheduler.loop.run_tick`, `publish.browser_flow.CONFIRM_TIMEOUT_SECONDS`),
  not on the package.
- **Behaviour changes:** a change on purpose updates the characterization test
  that pins it. Regenerate goldens with
  `CHARACTERIZATION_UPDATE=1 uv run python -m pytest tests/unit/test_characterization.py`
  and review the diff.
- **Frontend:** render with `createElement`/`textContent`, never `innerHTML`
  with data. A module-level `let` is reassigned only inside its own module.
- **Names:** use named constants, not literals, for limits, timeouts and page sizes.

## GOTCHAS

- **Database location:** the operator's real database is `runtime/autonomedia.db`.
  Tests get a temporary one from `tests/conftest.py`; never open the real one.
- **Formatting:** `ruff check` alone applies fixes (`fix = true` in `pyproject.toml`).
  Use `just lint` to only report.
- **One process:** `autonomedia` runs the web app, scheduler, backups and worker
  on one event loop. Blocking I/O in any of them stalls all of them.
- **Async storage:** `core/database/async_api.py` wrappers run the sync
  function in a worker thread (`asyncio.to_thread`). Never hold `_db_lock`
  in async code while awaiting one: the worker thread would wait on it forever.
- **Ids and order:** ids are UUIDs, and the day's seeded shuffle tie-breaks on
  them. A test that asserts rank order must fix the ids
  (see `test_characterization.py`).
- **The operator's app:** it runs on port 8000. Never stop it. Frontend files
  are served from disk, so edits reach it on the next page load.
- **Rail refresh:** `rail.js` `refreshRail()` runs one more request after a poll
  already in flight, because that poll may predate the change (pinned by
  `test_a_refresh_during_a_poll_still_shows_the_new_state`).

## DON'T TOUCH

- `plans/2026-12-16_PUBLISHING_PLAN.md`: frozen.
- `_archive/`: history only. Never import from it and never edit it.
- `runtime/` (database, browser profiles, backups) and the operator's `.env` /
  `~/.env` files.
- `frontend/static/vendor/`: vendored CSS. See its `PROVENANCE.md`.
- `tests/fixtures/schema/*.sql`: snapshots of shipped schema versions. Add new
  ones; never edit the old ones.

## Development Protocol

### Session Hygiene

- `git status` must be clean before starting any task. Dirty tree from a
  prior session → stop, do not layer new edits on top.
- One task = one concern. If a task reveals a second unrelated issue
  (e.g. fixing an import breaks on a missing dependency), stop and report
  both as separate items rather than fixing the second inline.

### Verification Before Claiming Done

- Any file edit to a `.py` file: run `py_compile` on it before reporting
  success. A diff that "looks right" is not verification.
- Any import path change: `import` the actual module (not just compile)
  to catch runtime NameErrors/ModuleNotFoundErrors that compilation
  won't surface.
- Any dependency added implicitly via new code (new `import`): declare it
  in `pyproject.toml` in the same task, don't leave it to fail later.

### Rename / Move Discipline

- Any file or module rename: `grep -rn` the old path across the full
  repo before considering the task complete. Report the grep result,
  even if empty.
- Never leave two structures for the same concern (e.g. old + new
  directory both holding live code). Archive old versions explicitly
  to `_archive/`, don't delete, don't leave in place unmarked.

### Failure Reporting

- If a command fails (commit, hook, test, import), report the failure
  and stop. Do not pivot to an adjacent task and present it as if the
  original was resolved.
- If a fix cannot be fully verified (e.g. no DB access to confirm a
  migration), say so explicitly — do not present an unverified change
  as confirmed working.

### Environment

- This project uses `uv` exclusively. Never invoke bare `python`, `pip`,
  `pytest`, or `uvicorn` — always `uv run <cmd>`.
- `.python-version` is managed by `uv`; do not modify without checking
  impact on `uv sync`.

### Git Workflow

- Prefer `/commit --dry-run` to review proposed atomic splits before applying. Never invoke `/commit --push` without explicit instruction.
- Never call `git commit` directly via bash.
