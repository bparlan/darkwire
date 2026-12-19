# AUTONOMEDIA - FRAMEWORK.md

## System Architecture Overview

Autonomedia is a local-first, modular authoring runtime: it captures ideas, turns each into per-platform drafts with a local model (once, then stored), lets a solo creator review and edit them in a local rail, and publishes one approved draft when the operator explicitly asks. Publishing is off by default and platform-by-platform; the scheduler never composes on its own. The contract lives in [SPEC.md](./SPEC.md).

### Core Architectural Principles
1.  **Local-First Autonomous Runtime:** Operates on the user's machine for direct control and offline capability.
2.  **Modular & Extensible:** Components (schedulers, AI, platform adapters) are independently replaceable and extendable.
3.  **Browser-First Interaction:** Employs Playwright for human-like web interactions, ensuring platform independence.
4.  **Async-Native:** Built for non-blocking I/O and efficient task handling, supporting scalability.
5.  **Deterministic Outputs:** Aims for predictable results in content generation and scheduling.

### System Map Links

-   **Scope:** [SPEC.md](./SPEC.md) (current contract) and [WORKFLOW.md](./WORKFLOW.md) (process).
-   **History:** the former data-flow, UI-flow and interaction-matrix maps are frozen in
    `_archive/legacy/docs/` and describe the retired publishing system.


# TECHNOLOGY STACK

## Language

Python 3.12+

Reasoning:
- mature Playwright ecosystem
- async ecosystem strong
- AI integrations trivial
- good tooling
- compatible with pi workflows


## Platform Integration Strategy

-   **Modular Adapters:** Each social platform is integrated via a dedicated `Platform Adapter` (e.g., MastodonTaskHandler) in `src/autonomedia/platforms/`. These adapters hold the site URL, selectors and formatting rules, drive a real browser session, and type a draft into the composer without submitting it. They contain no API or OAuth code: authentication lives in the browser profile.
-   **Content Adaptation:** As part of Milestone 1 (Multi-Platform Expansion), content will be dynamically adapted for platform-specific constraints (character limits, media types) and tone guidelines (professional for LinkedIn, punchy for X, community-focused for Mastodon). This ensures optimal presentation across diverse networks.


# PACKAGE MANAGEMENT

Use uv.

Never use:
- pip directly
- poetry initially

Reasoning:
- faster
- cleaner dependency resolution
- modern workflow
- reproducible environments

Installation:

```bash
brew install uv
````

Project init:

```bash
mkdir -p ~/devcode/autonomedia
cd ~/devcode/autonomedia
uv init
```

---

# CORE DEPENDENCIES

```bash
uv add playwright
uv add fastapi
uv add pydantic
uv add python-dotenv
```

Dependencies are declared in `pyproject.toml`; SQLite access uses the standard
library `sqlite3`, logging uses the standard library `logging`.

Install browser:

```bash
playwright install chromium
```

---

# TEMPLATE EDGE CASE HANDLING

## Content & Idea Verification Status Synchronization

-   The system generates and manages content variants for `Ideas`. These variants require verification (e.g., against the Whitelist Contact Truth Registry) before posting.
-   Templates responsible for displaying content status MUST gracefully handle missing or pending verification statuses for `Ideas` and their generated posts.
-   Never assume verification status completeness; always check for key existence (e.g., `idea.posts.verification_status`).

### Concurrent Scheduling & Approval Safety

When processing or approving `Idea` posts concurrently, use robust mechanisms (like database-level row locking) to prevent race conditions. Two simultaneous requests could both pass a status check before either writes, leading to duplicate posting attempts or inconsistent schedules. In this runtime the shared SQLite connection is guarded by a module-level
`threading.RLock` around every execute+commit pair, so check-then-write
sequences cannot interleave between worker threads. Keep that lock in place for
any new write helper; do not introduce a second connection or a second locking
convention.

### Optimized Status Building

Building verification and scheduling statuses for `Ideas` and their associated posts should be consolidated into a single-pass logic flow. Avoid separate filtering and status checks, as this increases maintenance burden and potential for divergence. Integrate status building inline during `Idea` and post iteration.

# ASYNC DESIGN EXPLANATION

## Why Async?

Browser automation spends most time waiting:

* pages loading
* selectors appearing
* network responses
* AI requests
* queue events

This is IO-bound work.

Async allows:

* one runtime handling many operations efficiently
* future concurrency
* scalable scheduling
* lower resource waste

Example:

Without async:

```text
wait browser
wait network
wait AI
wait queue
```

With async:

```text
multiple tasks progress simultaneously
```

This becomes critical later for:

* client accounts
* multiple workers
* analytics jobs
* background rewriting

---

# PLAYWRIGHT PHILOSOPHY

## Accessibility-First Selectors

Playwright excels at semantic selectors.

Preferred APIs:

```python
page.get_by_role()
page.get_by_label()
page.get_by_text()
```

Advantages:

* resilient to redesigns
* aligned with accessibility metadata
* easier debugging
* more readable automation

Example:

Bad:

```python
page.locator("div > div:nth-child(4) button")
```

Good:

```python
page.get_by_role("button", name="Post")
```

## PLAYWRIGHT POLICY

Prefer accessibility selectors. Violations are architectural debt.

```python
page.get_by_role("button", name="Post")   # correct
page.locator("div:nth-child(5) > span > button")  # never
```

Use: `get_by_role()`, `get_by_label()`, `get_by_text()`
Avoid: CSS chains, nth-child, fragile DOM traversal.

---

# DATABASE

There is exactly one data layer: a local SQLite file
(`runtime/autonomedia.db`, override `AUTONOMEDIA_DB_PATH`), owned by
the `src/autonomedia/core/database/` package. No server, broker or ORM sits in between.

- The module is the single schema source of truth; migrations are idempotent
  `ALTER TABLE` / rebuild steps run by `init_db`.
- One shared connection guarded by a module-level `RLock`; calls are synchronous
  and are wrapped for the asyncio scheduler by `_to_async`.
- Moving to a server database would be a new adapter behind the same façade; no
  code path assumes Postgres today.

Google Sheets only acts as ingestion source.

For detailed schema definitions, table structures, and ingestion strategies, see [DATA.md](./DATA.md).
# LOCAL PROCESS PHILOSOPHY

# LOCAL PROCESS PHILOSOPHY

Use native local runtime.

Avoid Docker initially.

Reasoning:

* browser automation simpler
* macOS compatibility easier
* lower debugging complexity
* persistent profiles easier

Recommended local tooling:

* uv
* tmux
* launchd
* native processes

---

# LOGGING STACK

Use the standard library `logging` via `src/autonomedia/core/logging.py`
(`configure_logging()` sets level and a plain `platform | message` format).

No structlog, no JSON pipeline, no per-module handlers.

Reason:

* machine readable
* pi-compatible
* searchable
* future analytics friendly

---

# BROWSER PROFILE MANAGEMENT

Each platform has isolated profile, selectors, posting logic, validation. No universal adapter.

Profiles stored under:

```text
browser/profiles/
```

Never share browser state across platforms.

---

# FUTURE STACK EXPANSIONS

Planned future capabilities, aligned with the phased roadmap:

-   **Milestone 1 (Multi-Platform Expansion):** Enhanced client account isolation, multi-platform support.
-   **Milestone 2 (Advanced AI & Content Control):** Semantic memory, analytics intelligence, advanced knowledge retrieval for AI.
-   **Milestone 3 (Analytics, Monitoring & Refinement):** Comprehensive analytics intelligence and advanced monitoring capabilities.
-   **Milestone 4 (Extensibility & Future Growth):** Plugin architecture for new capabilities and agent-to-agent collaboration.

Current architecture must preserve compatibility with these future developments.
---

# PIPELINE INTEGRITY RULE: EXPLICIT DISPATCH

Async workers in a modular pipeline MUST explicitly invoke downstream handlers. Database status updates alone do NOT constitute execution. Any async queue processor that lacks a dispatch block (e.g., calling `publish_mastodon`, `execute_x`, etc.) will silently succeed on schema changes but never achieve the business goal. Future implementations of `PostingSecretary` or similar workers MUST include a dispatch phase before concluding with status updates.

---

# UX ARCHITECTURE

We build an "autonomous media operations system" with a user-centric design, not a basic web app. The UI provides a clear, actionable overview of `Idea` campaigns and system health.

## UI Framework Strategy

Autonomedia ships one UI: a vanilla HTML/JS dashboard.

-   **`frontend/public/index.html` + `frontend/static/app.js`:** single page, fetches the JSON API, no build step, no framework.
-   **FastAPI JSON routes:** `src/autonomedia/web/routers/{health,ideas,contents,brands,preview,compose,connections,schedule,publish}.py`. No server-side templating (no Jinja2) and no React/JSX anywhere in the tree.

Constraints:
-   Prioritize "Fewer clicks to resolve work" over "Fewer pages."
-   Utilize "Phase 3 Domain Extraction" for logical grouping of functionality.

Domains:
-   **Command Center:** Operational overview, triage, action queue (pending approvals, failures related to `Ideas`).
-   **Content:** Dedicated backlog and `Idea` management, creation, and editing.
-   **Brands:** One ledger of brands and their per-platform handles; explicit tokens resolve before rendering, and stale, missing or archived identity is visible.
-   **AI Review:** First-class subsystem for inspecting AI-generated diffs, regenerating variants, and approving `Idea` output.
-   **Platforms:** Dedicated integration health (session cookies, auth limits for platform adapters).
-   **Analytics:** Dedicated feedback layer for `Idea` performance and system health.


# PROJECT LAYOUT

```
autonomedia/
├── docs/                    # Canonical documentation
│   ├── CHANGELOG.md        # Version history
│   ├── DATA.md             # DB schema & storage
│   ├── FRAMEWORK.md        # Design principles & stack rules
│   ├── MILESTONES.md       # Milestone objectives & history
│   ├── PLAYBOOK.md         # Operator guide & failure modes
│   ├── ROADMAP.md          # Vision & strategic alignment
│   ├── SPEC.md             # Functional requirements
│   ├── WORKFLOW.md         # Process: increments, gates, closure
│   ├── state.json          # Live lifecycle pointers
│   ├── milestones/         # Milestone contracts (M{X}.md)
│   ├── specs/              # Technical specs (M{X}S{Y}.md)
│   ├── verifications/      # Verification contracts
│   └── archive/            # Milestone closure records
├── runtime/                 # Ephemeral state (browser profiles, sessions, temporary files)
│   ├── browser_profiles/
│   ├── sessions/
│   └── tmp/
├── scripts/                 # Utility scripts
│   ├── checks/             # Diagnostics & platform verifications
│   └── db/                 # Migrations & schema updates
├── src/                     # Application code
│   ├── autonomedia/
│   │   ├── __init__.py     # Single version source (__version__)
│   │   ├── scheduler.py    # scheduler loop (selects, composes; live publish gated)
│   │   ├── run_manual.py   # One-shot manual compose entrypoint
│   │   ├── agents/         # Local agent helpers (analytics_assistant)
│   │   ├── ai/             # freellmapi/ (live draft rewrite)
│   │   ├── api/            # API helpers (health.py, router.py)
│   │   ├── browser/        # Playwright provider (profile, fingerprint, human-speed typing)
│   │   ├── checks/         # runtime checks
│   │   ├── cli/            # operator CLI
│   │   ├── content/        # brands.py, drafts.py, generate.py, render.py,
│   │   │                   # mention_registry.json (legacy import source)
│   │   ├── core/           # database.py, logging.py, poller.py, status.py,
│   │   │                   # config/settings.py, platform/{base,__init__}.py,
│   │   │                   # observability/, analytics/, storage/, utils/
│   │   ├── ingestion/      # content ingestor and CSV import
│   │   ├── platforms/      # mastodon/, linkedin/, x/, threads/, bluesky/,
│   │   │                   # facebook_pages/ (compose + permalink verifiers)
│   │   └── web/            # app.py (FastAPI), main.py, routers/{health,ideas,
│   │                       # contents,brands,preview,compose,connections,
│   │                       # schedule,publish}.py; rail UI in frontend/
│   └── ...
├── storage/                 # Persistent outputs (logs, screenshots, exports)
├── frontend/                # Rail UI (public/index.html, static/app.js)
├── tests/                   # Unit, integration, and e2e tests
└── pyproject.toml           # Project metadata and dependencies (uv)
```
# PROJECT LAYOUT (DETAILED)

The tree above is the canonical view. This section records only what has a
lifetime longer than one milestone.

- `docs/milestones/M{X}.md` — milestone objectives; `docs/specs/M{X}S{Y}.md` — specs.
  `docs/verifications/` and `docs/archive/` appear per milestone;
  `docs/archive/M24-closure.md` is the latest.
- `runtime/browser_profiles/<slug>/` — one Chromium profile per platform, holding
  `session.json` (`handle`, `verified_at`, `viewport`, `user_agent`; no secrets).
- `storage/{logs,screenshots,exports}/` — runtime artifacts, gitignored.
- `tests/{unit,integration,e2e,ai,fixtures}/` — the pytest suites the pipeline runs.
  Retired suites live in `_archive/legacy/tests/` and are not collected.

# WEB APPLICATION ARCHITECTURE

`src/autonomedia/web/app.py` is the single FastAPI app; routers live in
`src/autonomedia/web/routers/` (`health`, `ideas`, `preview`, `connections`, `contents`). The dashboard is
vanilla HTML/JS in `frontend/public/index.html` + `frontend/static/app.js` —
no React, no Jinja2 templates. Routes are registered in `app.py`; nothing
starts a second FastAPI app.

# DIRECTORY ROLES

## docs/
Canonical documentation layer. All project knowledge lives here.

- **MILESTONES.md**: Tracks all milestones with lifecycle status
- **SPEC.md**: System architecture and public APIs
- **FRAMEWORK.md**: Technology choices and architectural patterns
- **PLAYBOOK.md**: Operational procedures and failure mode handling
- **RUNTIME.md**: Execution model and observability patterns
- **DATA.md**: Database schema and data flow
- **ROADMAP.md**: Project vision and phased roadmap
- **AI_FLOW.md**: AI rewrite pipeline documentation
- **CHANGELOG.md**: Version history and changes

## runtime/
Ephemeral state - not committed to git.

- **browser_profiles/**: Chromium profiles for each platform
- **sessions/**: Active browser sessions
- **tmp/**: Temporary files

## scripts/
Operational scripts for maintenance and diagnostics.

- **checks/**: Health checks and status monitoring
- **db/**: Migrations, updates, and verification utilities

## src/
Application source code.

- **autonomedia/**: Main package
  - **core/**: Core infrastructure (workers, logging, DB, observability)
  - **agents/**: AI agents (PostingSecretary)
  - **ai/**: AI modules (planner, analysis, rewriting)
  - **apps/**: Application entry points (worker)
  - **content/**: Content processing (transforms)
  - **database/**: Database layer (client, schema)
  - **ingestion/**: Content ingestion
  - **platforms/**: Platform-specific handlers
  - **web/**: Web application (API, templates)

## tests/
Test suites organized by type.

## storage/
Persistent outputs - committed to git.

- **logs/**: Runtime logs
- **screenshots/**: Browser screenshots
- **exports/**: Published content exports

# MILESTONE LIFECYCLE

1. **Proposal**: Milestone documented in `specs/` directory
2. **Implementation**: Code and tests added per specification
3. **Verification**: Verification document created in `verifications/` directory
4. **Review**: Review document created in `reviews/` directory
5. **Approval**: Milestone approved by team
6. **Completion**: All requirements verified, code merged
7. **Archival**: Moved to `docs/milestones/archive/` with full documentation

# CONFIGURATION

- **pyproject.toml**: Project metadata, dependencies, build config
- **pytest.ini**: Pytest configuration
- **.pre-commit-config.yaml**: Git hooks configuration
- **justfile**: Convenience commands for common tasks

# DEPENDENCY MANAGEMENT

- **Package manager**: `uv` (never pip or poetry)
- **Dependencies**: Declared in `pyproject.toml`
- **Virtual environment**: `.venv/` (managed by uv)

# EXECUTION MODEL

## Async-First Runtime

Asyncio throughout. No synchronous blocking.

Main components:
- scheduler loop (`src/autonomedia/scheduler/`) and `run_manual.py`
- per-platform browser profiles (`runtime/browser_profiles/<slug>/`)
- platform handlers — `compose()` only
- SQLite facade (`src/autonomedia/core/database/`)
- structured logging (`src/autonomedia/core/logging.py`)
- FastAPI app + vanilla dashboard (`src/autonomedia/web/`, `frontend/`)

## Scheduler Execution

Each tick asks `select_next()` for at most one approved, unpaused content. The
selection evaluates the repeat interval, per-platform daily caps, platform and
global gaps, the 72-hour same-link window, and idea/content/platform pauses.
`off` does nothing, `dry` logs the selection, and `live` publishes it when
`PUBLISH_ENABLED=true` and the platform is in `PUBLISH_PLATFORMS`. A global halt
stops the loop without clearing approvals.

Composition is not part of the tick. It runs only from an explicit preview
action (`POST /api/ideas/{id}/compose/{platform}` or `compose-one-shot`) and
types the stored draft without submitting.

## Error Resolution

There is no automatic retry after a publish click. A failed or ambiguous publish
records `needs_review`, writes evidence, and sets the global halt; the operator
inspects the screenshot and clears the halt before an explicit retry. A missing
or expired session records `needs_auth`. Both outcomes leave the content
approved and paused only by the halt, not by a hidden retry budget.

## High-Level Flow

```text
Operator captures or imports an idea and generates one stored draft per
platform
→ Operator edits, approves or pauses each contents row
→ Scheduler tick (or explicit operator publish) asks select_next() for one
  approved content
→ check_publish_ready validates enablement, approval, session, platform flag,
  caps, gaps, link window and the rate minimum
→ claim_content_for_publish wins one atomic claim and appends an `attempting`
  row
→ The publish path opens the platform profile and types the stored draft
→ click_publish clicks exactly one control
→ Wait for the platform's permalink; on Mastodon, fall back to the timeline
→ Screenshot + observed text
→ finish_publish_attempt: published (proof), needs_review (ambiguous),
  or needs_auth (profile/composer missing)
→ No automatic retry; the next due content is computed from history
```

Composition and publishing are separate. The operator is the approval gate; the
scheduler only decides *when* an already approved row may run.

## Publish Flow (M21-M23)

```text
Operator presses Publish now (or POST /api/contents/{content_id}/publish)
→ check_publish_ready: PUBLISH_ENABLED, content exists, platform implemented and
  enabled in PUBLISH_PLATFORMS, approved and unpaused, idea unpaused, non-empty
  draft, green session, caps/gaps/link window (halt and repeat ignored)
→ claim_content_for_publish: one atomic claim per content
→ start_publish_attempt: `attempting` row with the draft's content_id
→ Open the profile, type the stored draft verbatim
→ click_publish: exactly one click; per-platform permalink recognition
→ Screenshot + observed text
→ finish_publish_attempt: published (proof), needs_review (ambiguous),
  or needs_auth (profile/composer missing)
→ No retry, no attempt_count increment, no second concurrent publish
```

---

# LOGGING POLICY

Structured JSON. Required fields:
- `timestamp`, `platform`, `task_id`, `worker_id`, `status`, `duration`, `screenshot_path`, `retry_count`, `error_metadata`

---

# BROWSER EXECUTION FLOW

```text
load persistent profile for the platform
→ open a fresh page
→ open the composer (per-platform selector)
→ type the draft at human speed
→ verify the composer holds the text
→ capture screenshot
→ log compose success
```

The compose flow stops at compose. Publishing is implemented only in
`src/autonomedia/publish/` and is the single place a publish control is clicked.

---

# HUMAN-LIKE EXECUTION RULES

Required:

- randomized delays
- pacing jitter
- realistic timing
- avoid robotic execution

Avoid:

- instant interactions
- burst posting
- identical timing

---

# FAILURE POLICY

- Failed post: capture screenshot, logs, DOM snapshot.
- Successful post: capture final screenshot, URL, timestamp.

### Excluded Platform Audit Trail

When platforms are excluded during queue processing, log the exclusion with sufficient context for later auditing. This prevents silent data loss and supports debugging of approval workflow issues.

---

# SESSION RECOVERY

If auth invalid:

- pause posting
- notify operator
- require manual recovery

Avoid automatic re-login systems initially.

---

# PI OPERATIONAL ROLE
- modular services
