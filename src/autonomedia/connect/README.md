# `connect/`

Connect a platform without pasting a key (M28; plan
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md` §3 Phase 3).

| Module | Holds |
|---|---|
| `flows.py` | `status`, `start`, `finish`, `forget`, the per-platform flows, pending-flow and credential files |

- A flow's `start` returns one step: `sign_message` (Lens), `sign_typed_data`
  (Farcaster's signer request, EIP-712), `open_url` (Mastodon, Threads,
  Bluesky), `approve_in_app` (Nostr bunker) or `scan_qr` (Nostr
  nostrconnect). `finish` takes the signature or code, checks it, stores the
  credential, and drops the flow's secrets. Lens's `start` answers
  `choose_account` (and starts nothing) when the wallet has several accounts;
  start again with `account`.
- `flow_state` says whether a flow is pending, finished or expired. The
  outcome stays until the flow's expiry, so the dialog can see Bluesky's
  callback page finish it.
- Pending flows: `runtime/api_tokens/connect_flows.json` (0600), 10-minute
  expiry, so a flow can start in the dashboard and finish in the CLI. Every
  read-change-write holds the file's lock (`token_store.update_private_json`)
  and expired flows are pruned on every read.
- Credentials: `runtime/api_tokens/<platform>.json` (0600). `settings` reads
  them when the `.env` value is unset (`settings.stored_credential`).
- `forget` deletes a platform's credential file and pending flows (the
  Platforms page's Remove calls it); `.env` is never touched.
- A platform refusal or lost connection during `start`/`finish` becomes an
  `ActionError` (`platform_errors`); a transport error names only its type.
- Front ends: actions `connect.status` and `connect.flow` (read), `connect.start`,
  `connect.finish` and `connect.forget` (operator only); routes `/api/connect/*`; the dashboard's
  Connect dialog (`frontend/static/connect_dialog.js`).
- Adding a method: a `_<platform>_start` / `_<platform>_finish` pair, an entry
  in `METHODS`, tests with a mock transport.
