# Darkwire

**Stay on the wire, stay off the grind.**

A quiet, local-first publishing tool: it turns your ideas into platform-ready
drafts, lets you review and approve them, and keeps your channels alive on
every platform, posting one approved draft at a time under pacing rules you
set.

_Independent open-source project · 2026 – present._ Formerly Autonomedia: the
Python package, the commands (`autonomedia`, `autonomedia-ideas`) and the
`AUTONOMEDIA_*` settings keep that name for now.

> [!WARNING]
> Darkwire is a personal tool under active development. Schemas, settings and
> platform adapters still change. Run it supervised, and read
> [Use with caution](#use-with-caution-browser-automation) before turning on
> browser-based publishing.

---

## What it does

- **Ideas to drafts.** Write an idea once; Darkwire drafts it for each target
  platform within that platform's limits (a language model rewrites when one is
  configured, a deterministic template otherwise). Ideas are one-shot or
  recurring, and recurring ideas keep a reserve of fresh rewrites.
- **Review before anything posts.** Every draft runs five mechanical checks
  (the link is present, no unresolved brand, only ledger-approved mentions,
  within the character limit, not a near-copy of an earlier version); you
  approve, edit, reject or pause it.
  Editing creates a new version and revokes the old approval, so only the text
  on screen can be published.
- **A brand ledger instead of guessed handles.** `{{brand:key}}` in an idea
  resolves to the right account on each platform, or to a hashtag when that
  platform has no recorded handle. Unknown brands block publishing.
- **A scheduler that explains itself.** Approved drafts are picked one at a
  time, most overdue first, under daily caps, per-platform and global gaps, a
  link-reuse window and growing repeat intervals. The Scheduler and Timeline
  views show what is next, what was posted and why anything is blocked.
- **Publish with proof, or stop.** Every post is proven by the platform's own
  link and kept with evidence. Anything unclear parks the draft and halts that
  platform until you look; nothing is retried behind your back.
- **Hot topics.** On request, Darkwire reads public feeds (news, trends,
  Hacker News, Reddit, Mastodon and Bluesky trends) for your watch terms and
  brands, and groups them into topics that cite their sources. **Use topic**
  starts a new idea from one.
- **Engagement and inbox.** Likes, reposts, replies, quotes and views of your
  recent posts, and one inbox of replies, mentions and quotes across
  platforms, read through the official APIs. Open an item to answer it where
  it lives; Darkwire never replies for you.
- **Stats.** Posts per day, outcomes, queue runway and recurring coverage.

Everything runs on your machine: one SQLite file, no hosted service, no
message broker.

## How it posts

Darkwire prefers each platform's official route. The browser is a fallback,
and the composer check (it types a draft, you press Post) never submits.

| Platform | Route | Credentials (`.env`) |
|---|---|---|
| Mastodon | Mastodon API | `MASTODON_ACCESS_TOKEN` |
| Bluesky | AT Protocol API (app password) | `BLUESKY_HANDLE`, `BLUESKY_APP_PASSWORD` |
| Threads | Threads API | `THREADS_ACCESS_TOKEN` (optional `THREADS_APP_SECRET`) |
| Farcaster | Neynar API (API-only) | `NEYNAR_API_KEY`, `NEYNAR_SIGNER_UUID` |
| Nostr | signed notes to relays (API-only) | `NOSTR_SECRET_KEY` (optional `NOSTR_RELAYS`) |
| Lens | Lens API, signless (API-only) | none: run `lens-login` once (optional `LENS_APP_ADDRESS`) |
| X | Buffer's API | `BUFFER_API_KEY` |
| LinkedIn | Buffer's API | `BUFFER_API_KEY` |
| Facebook Page | Buffer's API | `BUFFER_API_KEY` |

Buffer posts through each network's official API, so these accounts see
ordinary Buffer use; Buffer's free plan covers three channels. Each platform
is switched to its API under Settings → Publishing → *Post through the
official API*; an unswitched platform uses its browser profile. Setup steps
for every route are in [docs/PLAYBOOK.md](docs/PLAYBOOK.md).

---

## Quick start

Requirements: macOS or Linux, Python 3.12+, [`uv`](https://docs.astral.sh/uv/)
(the only supported package manager), and Chromium through Playwright for the
browser routes.

```bash
git clone https://github.com/bparlan/darkwire.git
cd darkwire
uv sync
uv run playwright install chromium
cp .env.example .env      # then add the credentials for your platforms
just init-db
just start                # dashboard and scheduler at http://127.0.0.1:8000
```

Then, in the dashboard:

1. **Settings → Publishing:** tick the platforms that post through their API.
2. **Platforms:** press **Check** on each card; it should turn green with your
   account. Browser-route platforms are connected here instead: a browser
   window opens and you sign in yourself.
3. **Brands:** add the accounts you mention, with a handle per platform.
4. **Ideas:** write an idea, pick its platforms, generate drafts.
5. **Review:** approve the drafts you want posted.
6. **First post:** each platform walks through a supervised first post
   (Platforms → first-post checklist) before the scheduler may post there.

Publishing is off until you turn it on (`PUBLISH_ENABLED=true` and the
platform listed in Settings → Publishing), and the scheduler starts in `off`
mode; `dry` shows what it would post without posting.

## Daily use

| View | For |
|---|---|
| Ideas | the backlog: create, target platforms, generate drafts, archive |
| Review | drafts waiting for a decision, with their checks |
| Inbox | replies, mentions and quotes from every API platform |
| Contents | every draft and version: edit, approve, pause, publish now |
| Brands | the brand ledger and per-platform handles |
| Platforms | connection state, checks, first-post checklist |
| Scheduler | queue, next due draft, blocking reasons, halt and resume |
| Timeline | what was posted and what the scheduler expects to post next |
| Topics | hot-topic research runs and their topics |
| Stats | output, outcomes, runway, engagement per post and platform |
| Settings | every operator setting, grouped, with its description |

The same actions are available from the command line
(`uv run autonomedia-ideas --help`), for example:

```bash
uv run autonomedia-ideas review                 # drafts awaiting review
uv run autonomedia-ideas schedule --json        # queue and blocking reasons
uv run autonomedia-ideas forecast               # what the next days look like
uv run autonomedia-ideas publish <content-id>   # one explicit publish
uv run autonomedia-ideas research run           # hot topics now
uv run autonomedia-ideas backup                 # copy the database
```

### Scripts (`just help` lists them all)

| Recipe | Does |
|---|---|
| `just start` | dashboard + scheduler in one process (http://127.0.0.1:8000) |
| `just run-scheduler` | scheduler only; refused while `start` runs |
| `just init-db` | create or migrate the database |
| `just connect <platform>` / `just revoke <platform>` | open a browser to sign in / drop a profile |
| `just health` | probe each connected browser profile |
| `just backup [list\|create\|restore FILE]` | verified database backups (`runtime/backups/`) |
| `just research [run\|list\|show ID]` | hot topics now, or browse runs |
| `just install-agent` / `uninstall-agent` / `agent-status` | start at login (macOS LaunchAgent) |
| `just test` / `lint` / `typecheck` / `fmt` | fast tests, ruff (no fixes), strict mypy, ruff format |
| `just skeleton` | regenerate the code map in `docs/skeletons/` |
| `just verify` | the full gate CI runs |

## Configuration

Operator settings (scheduler mode, caps, gaps, research sources, which
platforms use their API, and so on) live on the **Settings** page and are
stored in the database; `.env` can set their starting values, and a value
saved on the Settings page wins over it. Secrets live only in env files and
are never shown in the dashboard. Darkwire reads the project's `.env`, then
your home `~/.env` for the names `.env.example` documents (other keys there are
ignored); a variable already set in the environment wins over both.

| Setting | Default |
|---|---|
| Database | `runtime/autonomedia.db` (`AUTONOMEDIA_DB_PATH`) |
| Browser profiles | `runtime/browser_profiles/<platform>` |
| Publishing | off (`PUBLISH_ENABLED=true` to allow) |
| Scheduler mode | `off` (`dry`, `live`) |
| Drafting model | on; `AUTONOMEDIA_LLM=off` uses templates only |

The database, browser profiles and API tokens live under `runtime/`; post
evidence, logs and exports under `storage/`. Both are ignored by git, as are
exported CSVs in `docs/`.

### Environment variables

[`.env.example`](.env.example) documents every name with a comment; copy it
to `.env`. The main groups:

| Group | Names |
|---|---|
| Server | `AUTONOMEDIA_HOST`, `AUTONOMEDIA_PORT` (default `127.0.0.1:8000`), `AUTONOMEDIA_ALLOWED_HOSTS` |
| Storage and logs | `AUTONOMEDIA_DB_PATH`, `BROWSER_DATA_DIR`, `<PLATFORM>_BROWSER_DATA_DIR`, `AUTONOMEDIA_LOG_FILE` (`off` disables), `AUTONOMEDIA_LOG_MAX_MB`, `AUTONOMEDIA_LOG_BACKUPS` |
| Drafting model | `AUTONOMEDIA_LLM`, `FREELLMAPI_BASE_URL`, `FREELLMAPI_API_KEY`, `FREELLMAPI_MODEL`, `FREELLMAPI_REASONING_EFFORT` |
| Publishing | `PUBLISH_ENABLED`, `PUBLISH_PLATFORMS`, `PUBLISH_MIN_INTERVAL_SECONDS`, `AUTONOMEDIA_SAFE_MODE` (`1` forces publishing off) |
| Scheduler | `SCHEDULER_MODE`, `SCHED_TICK_SECONDS`, `SCHED_MIN_GAP_MINUTES`, `SCHED_GLOBAL_GAP_MINUTES`, `SCHED_LINK_WINDOW_HOURS`, `SCHED_LINK_WINDOW_SCOPE`, `SCHED_SOFT_POOL`, `SCHED_MAX_INTERVAL_DAYS`, `SCHED_PLATFORM_CAPS`, `POSTING_WINDOWS` |
| Maintenance | `AUTONOMEDIA_BACKUPS_KEEP`, `AUTONOMEDIA_SESSION_MAX_AGE_HOURS`, `AUTONOMEDIA_EVENTS_DAYS`, `AUTONOMEDIA_SCREENSHOTS_DAYS` |
| Drafts and brands | `COMPOSE_HOLD_SECONDS`, `BRAND_STALE_DAYS` |
| Platform URLs | `MASTODON_URL`, `LINKEDIN_URL`, `X_URL`, `BLUESKY_PDS_URL` |
| Platform secrets | see [How it posts](#how-it-posts), plus `BUFFER_CHANNELS` and `LENS_APP_ADDRESS` |

Operator settings in that list are starting values: a value saved on the
Settings page (or `autonomedia-ideas settings set KEY VALUE`) wins.

---

## Safety model

- **Off by default.** Publishing and the scheduler both start off.
- **Approved text only.** The posted text is the approved draft, verbatim.
- **One at a time.** A publish claims one draft; a second request is refused
  instead of posting twice.
- **Record before sending.** The attempt is written before anything is sent.
- **Prove it or park it.** A post counts as published only with the platform's
  link. A refusal posts nothing and can be retried; an unclear result is
  *needs review*, halts that platform and is never retried automatically.
- **Composer check never submits.** It types into the live composer and
  stops.

## Use with caution: browser automation

Darkwire is an independent, local-first tool for managing and publishing
content. Its browser-based publishing may break a platform's Terms of Service,
automation policy or developer rules. Platforms may detect automated activity,
limit features, remove content, or suspend or permanently disable an account.

By turning on browser-based publishing for a platform, you accept that:

- you are responsible for knowing and following that platform's current rules;
- you are responsible for the accounts, sessions and credentials you use with
  Darkwire;
- you take on the risks of automation the platform has not authorised;
- nothing guarantees that browser-based posting will keep working, stay
  permitted or go unnoticed;
- official APIs should be preferred wherever they exist and fit.

Some platforms forbid browser-based posting outright. X's automation rules, for
example, ban scripting its website; for X, post through Buffer's API ("X via
Buffer") or use the composer check (Darkwire types the draft, you press Post).

Darkwire is provided as is. Its maintainers do not guarantee account safety
and accept no responsibility for platform enforcement that results from its
use.

**On platform economics.** Social networks are commercial platforms whose
business often depends on advertising, engagement and control over
distribution. Independent publishing tools push against the line between
platform-controlled distribution and a publisher's own autonomy. Darkwire aims
to give publishers more control over their content and how it is distributed,
while respecting each platform's rules.

---

## Architecture

One Python process: a FastAPI dashboard and JSON API, an asyncio scheduler
loop and a job worker, a synchronous SQLite store, and one adapter per route
(official API clients in `apis/`, Playwright handlers in `platforms/`).

```text
Dashboard (FastAPI + plain JS)  ──>  SQLite store (ideas, contents, brands,
                                     connections, post_history, research)
                                          │
                     Scheduler loop ──────┤  one approved draft per tick
                     Job worker ──────────┤  reserve drafts, research, engagement
                                          │
                     publish/ ──> apis/ (Mastodon, Bluesky, Threads, Buffer,
                              │          Farcaster, Nostr, Lens)
                              └─> platforms/ (Playwright, per-platform profile)
```

Components, data flow and the reasons behind the main decisions are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Each source folder has its own
`README.md`.

| Path | Holds |
|---|---|
| `src/autonomedia/core/` | the SQLite store (`database/`, one module per table), migrations, settings, events, jobs, sessions, backups |
| `src/autonomedia/scheduler/` | the queue view, ranking, the tick and the loop |
| `src/autonomedia/publish/` | the one publish path: preflight, claim, API or browser, finish |
| `src/autonomedia/apis/` | official-API clients |
| `src/autonomedia/platforms/`, `browser/` | Playwright handlers and the session plane |
| `src/autonomedia/content/`, `ai/` | drafting, rendering, brand resolution, checks; the model rewrite |
| `src/autonomedia/research/`, `engagement/` | hot topics; numbers per post and the inbox |
| `src/autonomedia/web/`, `cli/` | API routers; `autonomedia-ideas` commands |
| `frontend/` | the dashboard (ES modules, no build step) |
| `tests/` | unit, simulation, integration (local site copies), e2e |
| `scripts/` | LaunchAgent, scope gate, code-map generator, one-off data scripts |
| `docs/` | architecture, spec, playbook, data model, changelog, workflow |
| `_archive/` | frozen history; never imported |

## Development

```bash
just test        # unit + AI-contract tests (fast)
just lint        # ruff, reporting only
just typecheck   # strict mypy over all of src/autonomedia
just fmt         # ruff format
just verify      # all of the above + skeleton check, simulation, integration, e2e
```

- Use `uv run <cmd>`; never bare `python`, `pip` or `pytest`.
- Agents and contributors: read [AGENTS.md](AGENTS.md) first.
- Changes are spec-driven: [docs/SPEC.md](docs/SPEC.md) holds the invariants,
  [docs/WORKFLOW.md](docs/WORKFLOW.md) the process, and
  [docs/CHANGELOG.md](docs/CHANGELOG.md) what changed.
- Tests never touch a real account or the operator's database; API clients are
  tested against mocked transports.
- Platform isolation: no shared profiles, cookies or selectors between
  platforms; submit selectors live only in `publish/`.

| Document | Covers |
|---|---|
| [docs/SPEC.md](docs/SPEC.md) | functional contract and invariants |
| [docs/PLAYBOOK.md](docs/PLAYBOOK.md) | operator procedures, platform setup, failure modes |
| [docs/DATA.md](docs/DATA.md) | database schema |
| [docs/ROADMAP.md](docs/ROADMAP.md) | direction |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | version history |
