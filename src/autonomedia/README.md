# `autonomedia` package

Darkwire's runtime: ideas become per-platform drafts, the operator approves
them, and the scheduler publishes at most one approved draft per tick.

| Folder / module | What it owns |
|---|---|
| `core/` | storage (`core/database/`), config, events, jobs, sessions, backups, migrations |
| `scheduler/` | the queue view, ranking, the tick and the scheduler loop |
| `publish/` | one publish attempt: preflight, claim, API or browser, finish |
| `apis/` | official-API clients (Mastodon, Bluesky, Threads, Buffer, Farcaster, Nostr, Lens) |
| `platforms/` | Playwright composer handlers, one per platform |
| `browser/` | browser profiles: launch, connect, session files, liveness probes |
| `content/` | draft rendering, brand tokens, mention rules, variant checks |
| `ai/freellmapi/` | the only AI call site for drafts: rewrite through the FreeLLMAPI gateway |
| `research/` | hot-topic research, run only when the operator asks |
| `engagement/` | numbers per published post and the replies inbox |
| `web/` | FastAPI app, request guard and routers (`/api/...`) |
| `cli/` | `autonomedia-ideas` commands |
| `rail.py`, `stats.py`, `alerts.py`, `timeline.py`, `history.py`, `results.py`, `forecast.py`, `review.py`, `review_steps.py`, `reserve.py` | read models and queues the dashboard shows |
| `worker.py` | the one background worker that drains the `jobs` table |

Entry points (`pyproject.toml`): `autonomedia` (web + scheduler, one process),
`autonomedia-scheduler` (scheduler only), `autonomedia-ideas` (CLI).
