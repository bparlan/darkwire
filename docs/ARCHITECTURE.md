# Darkwire architecture

How the pieces fit, how a post travels through them, and why it is built this
way. The binding contract (invariants with their tests) is [SPEC.md](SPEC.md);
the schema is [DATA.md](DATA.md); operator procedures are
[PLAYBOOK.md](PLAYBOOK.md). Each source folder also has a `README.md`.

## Components

```mermaid
flowchart LR
    subgraph Operator
        UI["Dashboard<br/>frontend/ (ES modules)"]
        CLI["autonomedia-ideas<br/>cli/"]
    end

    subgraph Process["One process: autonomedia (web/main.py)"]
        API["FastAPI app + guard<br/>web/"]
        SCHED["Scheduler loop<br/>scheduler/"]
        WORKER["Job worker<br/>worker.py"]
        MAINT["Backups + retention<br/>core/backup.py, retention.py"]
    end

    subgraph Domain
        CONTENT["Drafts and brands<br/>content/, ai/freellmapi"]
        PUBLISH["Publish path<br/>publish/"]
        READ["Read models<br/>rail, stats, alerts,<br/>history, results, forecast, review"]
        RESEARCH["Hot topics<br/>research/"]
        ENGAGE["Engagement + inbox<br/>engagement/"]
    end

    DB[("SQLite (WAL)<br/>core/database/<br/>runtime/autonomedia.db")]
    APIS["Official APIs<br/>apis/"]
    BROWSER["Chromium profiles<br/>browser/, platforms/"]
    LLM["FreeLLMAPI gateway<br/>(optional)"]

    UI --> API
    CLI --> CONTENT
    CLI --> PUBLISH
    API --> CONTENT
    API --> PUBLISH
    API --> READ
    SCHED --> PUBLISH
    WORKER --> CONTENT
    WORKER --> RESEARCH
    WORKER --> ENGAGE
    CONTENT --> LLM
    RESEARCH --> LLM
    PUBLISH --> APIS
    PUBLISH --> BROWSER
    ENGAGE --> APIS
    CONTENT --> DB
    PUBLISH --> DB
    READ --> DB
    RESEARCH --> DB
    ENGAGE --> DB
    SCHED --> DB
    MAINT --> DB
```

| Component | Where | Role |
|---|---|---|
| Web app | `web/app.py`, `web/routers/` | `/api/*` for the dashboard. On boot it migrates the database; when started by `autonomedia` it also runs the scheduler loop, backups and the job worker. |
| Request guard | `web/guard.py` | serves only loopback `Host` names and same-origin requests |
| Scheduler | `scheduler/` | every tick: build the view of approved drafts, rank the eligible ones, publish the first (live) or log it (dry) |
| Publish path | `publish/` | preflight, atomic claim, then the official API or one browser click, then proof and outcome |
| API clients | `apis/` | Mastodon, Bluesky, Threads, Buffer (X, LinkedIn, Facebook Pages), Farcaster, Nostr, Lens |
| Browser plane | `browser/`, `platforms/` | one persistent Chromium profile per platform; handlers type into composers and never submit |
| Content | `content/`, `ai/freellmapi/` | drafts written once and stored: brand tokens, optional model rewrite, deterministic render, mention guard, checks |
| Job worker | `worker.py`, `core/jobs.py` | one durable queue: reserve drafts, research runs, engagement reads |
| Read models | `rail.py`, `stats.py`, `alerts.py`, `timeline.py`, `forecast.py`, `review.py` | what the dashboard shows, derived from the scheduler view and the event log |
| Storage | `core/database/` | one SQLite connection behind one lock, one module per table; migrations in `core/migrations.py` |
| Event log | `core/events.py` | an append-only record of every claim, outcome, halt, decision and setting change |

## Data flow: from idea to proven post

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant UI as Dashboard / CLI
    participant C as content/drafts
    participant DB as SQLite
    participant S as scheduler (tick)
    participant P as publish/run
    participant X as API client or browser

    Op->>UI: write an idea, pick platforms
    UI->>DB: store idea
    UI->>C: ensure_draft(idea, platform)
    C->>C: resolve brand tokens, rewrite (if on), render, guard mentions
    C->>DB: save contents row (spec v1, unapproved)
    Op->>UI: review and approve the row
    UI->>DB: approved_at on that row only
    loop every SCHED_TICK_SECONDS
        S->>DB: schedule_snapshot
        S->>S: gates per row, rank eligible, select first
        S->>DB: record decision event
        S->>P: run_publish(content_id) (live mode only)
        P->>P: check_publish_ready (approval, pauses, brands, session, gaps)
        P->>DB: claim: append "attempting" row
        P->>X: post through the API, or type and click Publish once
        X-->>P: post link / proof (or none)
        P->>DB: finish attempt: published, failed, needs_auth or needs_review
    end
    Note over P,DB: no proof means needs_review: the platform halts, nothing retries
```

1. **Idea.** It enters through the dashboard, the CLI (`run_manual create`) or
   a CSV import.
2. **Draft.** `content/drafts.ensure_draft` stores one `contents` row per idea
   and platform. Editing appends a new spec row and revokes the old approval.
   For recurring ideas the worker's reserve job writes fresh variants ahead of
   time.
3. **Approve.** Approval is set on one `contents` row, the exact text that will
   be posted.
4. **Schedule.** `scheduler.schedule_view` reads one snapshot. It evaluates
   every gate per row: caps, gaps, link window, repeat interval, windows, pauses,
   halts, session and the first-post gate. Then it ranks the eligible rows.
   `run_tick` takes the first one.
5. **Publish.** `publish.run.run_publish` re-checks everything, claims, and
   posts through the platform's route. It counts the post as published only
   with the platform's own link.
6. **Afterwards.** The engagement job reads numbers and replies through the
   APIs. The rail, stats, alerts and history read the database and the event
   log.

## Key decisions and why

- **Local-first: one process, one SQLite file, no broker.**
  - Darkwire is a personal tool on one machine. A file database and a
    single-table job queue are enough, and they leave nothing to host.
  - A file lock (`core/instance.py`) keeps it to one scheduler per database.
  - Shutdown waits for the current tick (60 s grace) and never stops a publish
    halfway (SPEC INV-13).
- **The scheduler, worker, backups and web app share one event loop.**
  - This is why blocking work in an `async` path matters, and why a test
    rejects blocking calls in async routes.
  - The `async_*` storage wrappers run SQLite in a worker thread
    (`asyncio.to_thread`), and `/api/health` and `/api/connections` do
    their file reads there too.
- **Drafts are written once, stored, then shown.**
  - The model runs only when a draft is missing, never in the compose or
    publish path.
  - Rendering is deterministic, so preview, composer check and publish all read
    the same row (INV-3).
  - The AI layer may only rewrite text; it never orchestrates the runtime
    (AGENTS.md AI policy).
- **Approval belongs to a row, not an idea.** Text changed after approval can't
  inherit the approval (INV-8).
- **One draft per tick, judged from one snapshot.**
  - The view that explains why something is blocked is the same data that
    decides what posts (INV-9).
  - Ranking puts overdue recurring ideas first, then the platform that posted
    longest ago. A shuffle seeded by date and platform breaks ties, so the
    order is reproducible for a day.
- **Prove it or park it.**
  - The attempt row is written before anything is sent.
  - A post without the platform's link is `needs_review`. That halts the
    platform, and nothing is retried automatically (INV-6). Repeated failures
    of one draft pause it and halt its platform.
- **Official APIs first, the browser as a fallback.**
  - API routes avoid automating sites whose rules forbid it.
  - Browser handlers live in `platforms/` and never contain a submit; a test
    scans them. The one click lives in `publish/browser_flow.py`.
- **Brand handles are data, never guesses.**
  - `{{brand:key}}` resolves from the Brand Ledger. An unknown key stays
    visibly unresolved, and publishing refuses it (INV-10).
  - Only ledger accounts are ever tagged.
- **Only this machine drives the API.**
  - The API has no login and drives signed-in browser profiles.
  - So it binds to loopback and refuses foreign `Host` headers and cross-site
    requests (INV-11).
- **Settings are declared once.**
  - Every operator setting is a `SettingSpec` in `core/config/registry.py`,
    resolved saved > environment > default.
  - Secrets stay in env files only.
  - `AUTONOMEDIA_SAFE_MODE=1` forces publishing off (INV-12).
- **The schema only moves forward.**
  - Migrations are numbered in `PRAGMA user_version`.
  - A database with data is backed up and verified before migrating (INV-14).
  - Daily verified backups and retention keep `runtime/` bounded.
- **Modules map to concerns, and import paths stay stable.**
  - Storage is split by table under `core/database/`, the scheduler by step,
    and publish by phase.
  - Each package re-exports its public names, so callers import from the
    package (`autonomedia.core.database`, `autonomedia.scheduler`,
    `autonomedia.publish`).

## Where to change what

| Change | Start in |
|---|---|
| A new setting | `core/config/registry.py` (then `.env.example`) |
| A schema change | a new migration in `core/migrations.py` + `tests/fixtures/schema/` snapshot |
| A new gate or blocking reason | `scheduler/view.py` (`_evaluate_row`) and, if the manual path must enforce it too, `publish/preflight.py` |
| A new platform | `docs/PLATFORM_ABSTRACTION.md` "Extending to a new platform" |
| A new event kind | `core/events.py` `KINDS` |
| A new background job | a `JobKind` in `worker.py` with plan, ready and handle |
| A new dashboard section | a module in `frontend/static/`, wired in `views.js` and `app.js` |
