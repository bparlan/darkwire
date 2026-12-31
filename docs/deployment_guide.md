# Deployment Guide

ownwire runs on one machine: from a checkout, or in one container on a server (below). There is no
server database and no broker. Secrets come from the environment only.

## Requirements

- Python 3.12+ (`requires-python = ">=3.12"`)
- `uv` (the only supported package manager)
- Chromium for Playwright: `uv run playwright install chromium`

## Install

```bash
git clone <repo> autonomedia && cd autonomedia
uv sync
uv run playwright install chromium
cp .env.example .env        # paths and URLs only; no secrets required
just init-db                # idempotent schema creation
```

## Run

| Task | Command |
|---|---|
| Dashboard + API + scheduler (one process) | `just start` (`autonomedia`); a second copy exits naming the running one |
| Start at login (macOS) | `just install-agent`; `just agent-status`; `just uninstall-agent` |
| Operator CLI | `uv run autonomedia-ideas --help` |
| Recreate/upgrade schema | `just init-db` (also runs on every start) |
| Scheduler only, headless | `just run-scheduler`; mode is the `scheduler_mode` setting (`off\|dry\|live`); refused while `start` runs |
| E2E suite | `just test-e2e` |

## Environment

`.env.example` is the complete list. Groups:

- Storage: `AUTONOMEDIA_DB_PATH`, `BROWSER_DATA_DIR`, optional `*_BROWSER_DATA_DIR` overrides
- Compose and brands: `COMPOSE_HOLD_SECONDS`, `BRAND_STALE_DAYS`
- Draft rewrite: `AUTONOMEDIA_LLM`, `FREELLMAPI_BASE_URL`, `FREELLMAPI_API_KEY`,
  `FREELLMAPI_MODEL`, `FREELLMAPI_REASONING_EFFORT`. In the container AI writing is off until
  `AUTONOMEDIA_LLM=on` and an address and key are set; any OpenAI-compatible service works
- Publish: `PUBLISH_ENABLED`, `PUBLISH_PLATFORMS`, `PUBLISH_MIN_INTERVAL_SECONDS`
- Scheduler: `SCHEDULER_MODE`, `SCHED_TICK_SECONDS`, `SCHED_MIN_GAP_MINUTES`,
  `SCHED_GLOBAL_GAP_MINUTES`, `SCHED_SPREAD_MINUTES`, `SCHED_LINK_WINDOW_HOURS`, `SCHED_SOFT_POOL`,
  `SCHED_MAX_INTERVAL_DAYS`, `SCHED_PLATFORM_CAPS`
- Platform URLs: `MASTODON_URL`, `LINKEDIN_URL`, `X_URL`

No `DATABASE_URL`, no `REDIS_URL`. `tests/unit/test_operator_cli.py` asserts
`.env.example` covers every variable the code consumes.

## Files and state

- `runtime/` — SQLite database, one Chromium profile per platform (`session.json`), tmp
- `storage/` — logs, screenshots, exports (gitignored)
- `.env` — gitignored; never commit it

## On a server that other programs share

`compose.yaml` runs one copy that listens on **no port**. It has no login, so never add `ports:`, a
domain or a proxy to it. Check the container first, on your own computer: `just container-check`.

**Open the dashboard** from your computer, as a user who may read the volume (root):

```bash
ssh -N -L 8000:/var/lib/docker/volumes/<project>_socket/_data/darkwire.sock <server>
```

Then open http://127.0.0.1:8000. Keep 8000 on your side: Bluesky's sign-in is bound to it. Your own copy
of ownwire must be stopped, which it should be anyway.

**Move from your computer to the server.** Two copies do not know of each other.

1. Test the container there with its empty database.
2. Stop your own copy and run `uv run autonomedia-ideas move-out`. It writes a backup and locks itself.
3. Copy that backup, the `media` folder, and only the token files of platforms that shall post from there.
   Restore the backup while the app is stopped.
4. Start it. It rehearses, whatever your computer was set to, and `AUTONOMEDIA_SAFE_MODE` still blocks
   everything. Compare the queue.
5. Unlock publishing, then go live on the Today page.

**Back:** stop the server's copy first, bring its newest backup home, restore it, start. It rehearses again.

**Backups:** copy the volumes `backups` and `media` off the server. The volume `data` holds the
platforms' tokens: leave it out, or encrypt it first. After a loss you connect the accounts again.

**Secrets:** whoever is root there, or controls the panel that starts the containers, can read them. Give
the server only keys you can replace. The Nostr key is not one, so `compose.yaml` does not pass it on.

## Try a version before it is installed

```bash
just preview
```

opens http://127.0.0.1:8010 with sample data. Everything around ownwire is pretend: posts land on
http://127.0.0.1:8010/pretend, where you also find a pretend Telegram. It has no key, cannot reach the
network, and touches no other copy's data. `just preview fresh` starts again. `just preview FILE` shows a
copy of a backup, with the real ideas and notes in it, so treat that folder (`runtime/preview/`) like the backup.
Not pretend yet: Nostr, Lens, AI texts, and pictures on Threads, X, LinkedIn, Facebook and Farcaster.

## Verify an install

```bash
just check
uv run python -m pytest -q
curl -s localhost:8000/api/health
```

`/api/health` reports the version and section health without launching a browser. If it
responds, the data plane and the UI plane are wired correctly.

## Upgrades

`git pull`, `uv sync`, `just init-db`. Migrations are idempotent `ALTER TABLE` / rebuild steps
inside `init_db` — see `docs/DATA.md`.

## Publish scope

All six platforms can compose a draft. Live publish is bounded and
operator-gated: `PUBLISH_ENABLED=true` plus the platform in `PUBLISH_PLATFORMS`
(default `mastodon`), one click per attempt, with a minimum interval. Adding a
platform to that list requires its composer, click target and permalink proven
by a supervised real post first — see `docs/archive/M19-closure.md` and
`docs/archive/M24-closure.md`.
