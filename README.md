# **own**wire

**Your ideas never log off.**

[![CI](https://github.com/bparlan/darkwire/actions/workflows/ci.yml/badge.svg)](https://github.com/bparlan/darkwire/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)

**own**wire is an open-source publishing agent for one person. It drafts from your
ideas, waits for your approval, then schedules, posts and brings ideas back across
your networks.

It posts to **Mastodon, Bluesky, Threads, Nostr, Farcaster and Lens** through
their own APIs, and to **X, LinkedIn and Facebook Pages** through Buffer.

![The Review page: one sample idea, with its texts for Mastodon and Threads, and buttons to approve, edit or drop them](docs/images/review.png)

- **You approve the text.** What you approved is posted word for word. Automatic
  approval exists, but it is off until you switch it on.
- **It runs on your computer, or on your own server** in a closed container. One process and
  one SQLite file, with no ownwire account and no hosted service.
- **It proves every post.** A post counts only with the platform's own link. If
  the result is unclear, that platform stops until you look.
- **AI is optional.** A model can adapt your text; without one, templates do.

[Quick start](#quick-start) · [What it does](#what-it-does) ·
[How it posts](#how-it-posts) · [Safety model](#safety-model) ·
[Documentation](#documentation)

_Independent open-source project · 2026 – present._ Formerly Darkwire, and
Autonomedia before that: the repository is still called `darkwire`, and the Python package, the commands (`autonomedia`, `autonomedia-ideas`) and the
`AUTONOMEDIA_*` settings keep that name for now.

> [!WARNING]
> ownwire is a personal tool under active development. Schemas, settings and
> platform adapters still change. Run it supervised, and read
> [Use with caution](#use-with-caution-browser-automation) before turning on
> browser-based publishing.

**A good fit** if you publish as yourself or for a small project, want to read
every post before it goes out, and are comfortable in a terminal. **Not a fit**
if you need team accounts, a hosted service or a mobile app. The dashboard has
no login, so keep it on your own machine and never expose it to the internet.

---

## What it does

- **Ideas to drafts.** Write an idea once; ownwire drafts it for each target
  platform within that platform's limits (a language model rewrites when one is
  configured, a deterministic template otherwise). A category sets how often
  its ideas post; an idea can have its own frequency. Ideas are one-shot or
  recurring, and a recurring idea gets a refreshed text before it returns.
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
  link-reuse window and the interval you chose. An idea covers its whole interval,
  and several ideas share the days. The Calendar and
  Scheduler show what is next, what was posted and why anything is blocked.
- **Publish with proof, or stop.** Every post is proven by the platform's own
  link and kept with evidence. Anything unclear parks the draft and halts that
  platform until you look; nothing is retried behind your back.
- **Notes.** Keep a thought as you typed it, or send it to your own Telegram bot, and make it
  an idea later. No model or agent reads a note.
- **Your website's posts.** The Library lists them from the site's public list; *Share* makes
  up to three drafts to review, from the description, a passage or a question.
- **Articles for your website.** Write in Markdown or start from a note. ownwire checks
  the article, you approve it, and *Publish* sends it to your site's GitHub repository as a
  pull request, merged once the site's own check passes.
- **One question a day.** Today asks about a post that struck a chord, a note, a quiet
  topic or your view; the answer is a note. Fixed rules, no model, easy to switch off.
- **Only what you said.** In a draft made from your note, Review marks numbers, links and
  brands you did not write.
- **Hot topics.** On request, ownwire reads public feeds (news, trends,
  Hacker News, Reddit, Mastodon and Bluesky trends) for your watch terms and
  brands, and groups them into topics that cite their sources. **Use topic**
  starts a new idea from one.
- **Engagement and inbox.** Likes, reposts, replies, quotes and views of your
  recent posts, and one inbox of replies, mentions and quotes across
  platforms, read through the official APIs. Open an item to answer it where
  it lives; ownwire never replies for you. Hide senders you do not care about.
- **Results.** Which posts, ideas and platforms got a reaction; posts per day,
  outcomes, queue runway and recurring coverage under Details.
- **Connect without pasting keys.** OAuth for Mastodon, Bluesky and Threads,
  a wallet signature for Lens and Farcaster, a signer app for Nostr. The
  credential is stored for you only, and `.env` still wins.
- **Images.** One image per idea, your own file: metadata stripped, fitted
  to each platform, posted with alt text you approved (the model may draft
  it; you save it).
- **Setup and suggestions.** A setup checklist per platform, a weekly
  observer that turns your own post history into suggestion cards, a weekly
  recap and streak. Nothing changes without your click.
- **Trust that is earned.** Review outcomes per scope raise a band:
  *Familiar* sorts drafts first, *Trusted* offers "approve all passing",
  *Delegated* auto-approves under a daily cap and a veto window, only after
  you switch it on, and switches itself off on the first sign of trouble.
- **Chat and agents.** An optional chat panel answers from your data and
  proposes changes as cards you confirm. Agents (any MCP client) may read,
  draft and suggest through `autonomedia-mcp`; they never approve or publish.

Your data stays in one SQLite file on your machine. ownwire goes online only for
what you use: the platforms and Buffer, the drafting model, public feeds for hot
topics, and your own website.

## How it posts

ownwire prefers each platform's official route. The browser is a fallback,
and the composer check (it types a draft, you press Post) never submits.

| Platform | Route | Connect button | Or in `.env` |
|---|---|---|---|
| Mastodon | Mastodon API | OAuth: approve on your server | `MASTODON_ACCESS_TOKEN` |
| Bluesky | AT Protocol API | OAuth: approve on Bluesky | `BLUESKY_HANDLE`, `BLUESKY_APP_PASSWORD` |
| Threads | Threads API | OAuth (needs `THREADS_APP_ID`, `THREADS_APP_SECRET`, `THREADS_REDIRECT_URI`) | `THREADS_ACCESS_TOKEN` |
| Farcaster | Neynar API (API-only) | sign the signer request, approve in the app (needs `NEYNAR_API_KEY`) | `NEYNAR_API_KEY`, `NEYNAR_SIGNER_UUID` |
| Nostr | signed notes to relays (API-only) | a signer app (`bunker://` or QR) | `NOSTR_SECRET_KEY` (optional `NOSTR_RELAYS`) |
| Lens | Lens API, signless (API-only) | sign Lens's sign-in message in your wallet | none (`lens-login` in the CLI) |
| X | Buffer's API | none | `BUFFER_API_KEY` |
| LinkedIn | Buffer's API | none | `BUFFER_API_KEY` |
| Facebook Page | Buffer's API | none | `BUFFER_API_KEY` |

Buffer posts through each network's official API, so these accounts see
ordinary Buffer use; Buffer's free plan covers three channels. Each platform
is switched to its API on its card (Setup → Platforms → *Posts through*); an
unswitched platform uses its browser profile. Setup steps
for every route are in [docs/PLAYBOOK.md](docs/PLAYBOOK.md).

---

## Quick start

Requirements: macOS or Linux, Python 3.12+, [`uv`](https://docs.astral.sh/uv/)
(the only supported package manager), [`just`](https://just.systems/) for the
short commands, and Chromium through Playwright for the browser routes.

```bash
git clone https://github.com/bparlan/darkwire.git
cd darkwire
uv sync
uv run playwright install chromium
uv run autonomedia-ideas setup   # .env with a free port, and the database
just start                       # dashboard and scheduler in this terminal
```

Open the `url` that `setup` printed, usually <http://127.0.0.1:8000>. Keys for Buffer, Neynar and a
model go into `.env`; every other platform has a **Connect** button. Instead of `just start`,
`uv run autonomedia-ideas start` runs it in the background and `stop` ends it. Nothing is posted yet: publishing and the scheduler
both start off, so you can write and review drafts before connecting an account.

## First run: from idea to a live channel

The full walk-through is **[docs/GETTING_STARTED.md](docs/GETTING_STARTED.md)**.
In short:

1. **Today** asks for your timezone. Switch the mode there from *Off* to *Rehearsal* while you
   set up. The **Suggestions → Setup** card is your checklist: each platform climbs
   *Connected → Checked → First post confirmed → Reserve full → Runway 14
   days*.
2. **Platforms:** press **Connect** on each card, then **Post here**: it posts through the
   connection, turns the platform on and checks it. For Buffer, add its `.env` key, restart,
   choose Buffer under *Posts through*, turn the platform on and press **Check**.
3. **Brands:** add the accounts you mention, with a handle per platform.
4. **New idea** (`n`): paste a text and press `Enter`, or **More…** for every
   field; the drafts are written in the background. Attach an image and save its alt text
   now if you want one.
5. **Review:** read one idea's drafts side by side and press `Enter` to approve.
6. **First post, per platform:** **Publish now** in All drafts, open the link,
   then **Confirm first post** on the Platforms card. Until then the
   scheduler never posts there.
7. **Scheduler:** watch `dry` pick drafts, then switch to `live`. Add
   recurring ideas for runway.

Publishing needs *Publishing enabled* (`PUBLISH_ENABLED`) and the platform in
*Platforms allowed to publish*; the scheduler starts in `off` mode.

## Daily use

| View | For |
|---|---|
| Ideas | the Library: one row per campaign, its page, several changed at once |
| Notes | private thoughts that can become ideas or articles |
| Articles | texts for your own website: write, import, check, approve, publish on your site; every version kept |
| Review | one idea at a time: approve, drop, edit, undo |
| Inbox | replies, mentions and quotes from every API platform; hide a sender |
| All drafts | every draft and version: edit, approve, pause, publish now |
| Brands | the brand ledger and per-platform handles |
| Platforms | all about each platform: connection, first post, daily limit, how it posts |
| Categories | how often each kind of idea posts, and what fits |
| Scheduler | queue, next due draft, blocking reasons, halt and resume |
| Calendar (Week) | what posts when; drag a post to another time |
| History | what was posted, went wrong or was decided, day by day |
| Topics | hot-topic research runs and their topics |
| Results | the best posts, reactions per platform and idea; statistics under Details |
| Suggestions | setup checklist, quests, scorecard, weekly recap, suggestion cards |
| Settings | everyday settings, the rest under Advanced, a search, one Save bar |

`Cmd K` or `Ctrl K` finds any page, campaign, setting or command. Chat (`c`, when a
model is configured) opens beside any page; its changes wait for your confirmation.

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
| `uv run autonomedia-mcp` | the MCP server (stdio; an MCP client starts it) |
| `just test` / `lint` / `typecheck` / `fmt` | fast tests, ruff (no fixes), strict mypy, ruff format |
| `just skeleton` | regenerate the code map in `docs/skeletons/` |
| `just verify` | the full gate CI runs |

## Configuration

Operator settings live under **Setup** and are stored in the database: what
belongs to one platform (on or off, posts a day, API or browser, notes for the
model) on its card, the rest under **Settings**, everyday ones first; `.env` can set their starting values, and a value
saved on the Settings page wins over it. Secrets live only in env files and
are never shown in the dashboard. ownwire reads the project's `.env`, then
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
| Your website | `SITE_URL`, `SITE_REPOSITORY`, `SITE_GITHUB_TOKEN` (secret; needed to publish articles) |
| Telegram | `TELEGRAM_BOT_TOKEN` (secret; what you send to your bot becomes a note) |
| Platform URLs | `MASTODON_URL`, `LINKEDIN_URL`, `X_URL`, `BLUESKY_PDS_URL` |
| Platform secrets | see [How it posts](#how-it-posts), plus `BUFFER_CHANNELS` and `LENS_APP_ADDRESS` |

Operator settings in that list are starting values: a value saved on the
Settings page (or `autonomedia-ideas settings set KEY VALUE`) wins.

---

## Safety model

- **Off by default.** Publishing and the scheduler both start off.
- **Approved text only.** The posted text is the approved draft, verbatim. You
  approve each one, unless you switched on *Delegated* for that scope.
- **One at a time.** A publish claims one draft; a second request is refused
  instead of posting twice.
- **Record before sending.** The attempt is written before anything is sent.
- **Prove it or park it.** A post counts as published only with the platform's
  link. A refusal posts nothing and can be retried; an unclear result is
  *needs review*, halts that platform and is never retried automatically.
- **Composer check never submits.** It types into the live composer and
  stops.
- **First post by hand.** The scheduler posts on a platform only after you
  watched one post there and confirmed it.
- **The operator decides.** Agents and chat may read, draft and suggest;
  approving, publishing, connecting, brands and the publishing switches stay
  with you. AI proposes, code acts only after your confirmation.

## Use with caution: browser automation

ownwire is an independent, local-first tool for managing and publishing
content. Its browser-based publishing may break a platform's Terms of Service,
automation policy or developer rules. Platforms may detect automated activity,
limit features, remove content, or suspend or permanently disable an account.

By turning on browser-based publishing for a platform, you accept that:

- you are responsible for knowing and following that platform's current rules;
- you are responsible for the accounts, sessions and credentials you use with
  ownwire;
- you take on the risks of automation the platform has not authorised;
- nothing guarantees that browser-based posting will keep working, stay
  permitted or go unnoticed;
- official APIs should be preferred wherever they exist and fit.

Some platforms forbid browser-based posting outright. X's automation rules, for
example, ban scripting its website; for X, post through Buffer's API ("X via
Buffer") or use the composer check (ownwire types the draft, you press Post).

ownwire is provided as is. Its maintainers do not guarantee account safety
and accept no responsibility for platform enforcement that results from its
use.

**On platform economics.** Social networks are commercial platforms whose
business often depends on advertising, engagement and control over
distribution. Independent publishing tools push against the line between
platform-controlled distribution and a publisher's own autonomy. ownwire aims
to give publishers more control over their content and how it is distributed,
while respecting each platform's rules.

---

## Architecture

One Python process: a FastAPI dashboard and JSON API, an asyncio scheduler
loop and a job worker, a synchronous SQLite store, and one adapter per route
(official API clients in `apis/`, Playwright handlers in `platforms/`). Every
front end (dashboard, CLI, MCP server, chat) goes through one typed actions
layer, which checks who may do what.

```mermaid
flowchart LR
    operator([Operator<br/>browser, CLI]) -->|HTTP :8000| web[Dashboard + API]
    agents([Agents<br/>MCP clients]) -->|stdio| mcp[MCP server]
    web --> actions[Actions layer<br/>typed, permission-classed]
    mcp -->|agent origin| actions
    actions -->|draft| content[Drafts<br/>content, ai, media]
    actions -->|approve| db[(SQLite<br/>WAL)]
    content --> db
    worker[Worker<br/>refresh, reserve, observe, confidence] --> db
    db --> scheduler[Scheduler<br/>gates per draft]
    scheduler -->|1 per tick| publish[Publish<br/>preflight, claim, finish]
    publish --> transports[apis/ or browser flow]
    transports -->|HTTPS| platforms([9 platforms + Blossom])
```

And the path a post takes:

```mermaid
flowchart LR
    idea[Idea<br/>text, image, link] -->|generate| draft[Short and long text,<br/>a draft per platform]
    draft --> checks[Review checks]
    checks -->|pass| approve[Approve<br/>operator click]
    approve --> view[Schedule view]
    view -->|1 per tick| preflight[Preflight<br/>re-check, claim]
    preflight --> post[Upload + post]
    post -->|posted| live[Live post<br/>read back, linked]
    view -.->|gate fails| held[Held<br/>window, veto, image]
    post -.->|refused| failed[Failed<br/>nothing sent]
```

Interactive versions (pan, zoom, search, guided views, export) are in
[docs/diagrams/](docs/diagrams/): open
[architecture.html](docs/diagrams/architecture.html) and
[publish-flow.html](docs/diagrams/publish-flow.html) in a browser.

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
| `src/autonomedia/actions/`, `mcp_server/` | typed actions and permission classes; the MCP server over them |
| `src/autonomedia/connect/` | Connect flows: OAuth, wallet signing, signer apps; stored credentials |
| `src/autonomedia/media/` | image ingest, fitting per platform, alt text, holds |
| `src/autonomedia/observe/`, `progress/`, `chat/` | suggestion cards; setup checklist, scorecard and trust bands; the chat panel |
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

## Documentation

| Document | Covers |
|---|---|
| [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) | first run: connect, first idea, first posts, scheduler live |
| [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md) | the actions surface for agents, CLI and MCP |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | components, data flow, design decisions |
| [docs/diagrams/](docs/diagrams/) | interactive architecture and publish-flow diagrams |
| [docs/SPEC.md](docs/SPEC.md) | functional contract and invariants |
| [docs/PLAYBOOK.md](docs/PLAYBOOK.md) | operator procedures, platform setup, failure modes |
| [docs/DATA.md](docs/DATA.md) | database schema |
| [docs/ROADMAP.md](docs/ROADMAP.md) | direction |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | version history |

## License

Copyright (C) 2026 Barış Parlan. Licensed under the [GNU Affero General Public License v3.0](LICENSE).

You can use, study, change and share this code, also commercially. If you share a changed version, or let people use one over a network, you must offer them its source code under the same license.

Third-party parts keep their own licenses: WebTUI in `frontend/static/vendor/webtui` and the JetBrains Mono font embedded in some documents.

Contributions are welcome and are accepted under the same license: see
[CONTRIBUTING.md](CONTRIBUTING.md). Report a security problem as [SECURITY.md](SECURITY.md) says.
