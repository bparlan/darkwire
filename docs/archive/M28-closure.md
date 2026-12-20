# M28 - Closure Record

**Milestone:** M28 - Shared Connect Flow
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M28.md`
**Specs:** `docs/specs/M28S1.md`, `docs/specs/M28S2.md`
**Verification:** `docs/verifications/V-M28S1-01.md`, `docs/verifications/V-M28S2-01.md`
**Shipped:** v0.20.0 (M28S1: INC-30..32, commit `af2af22`), v0.21.0 (M28S2: INC-33..35, commit `57cd3cb`)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-30 | Connect flows (Lens, Farcaster, Mastodon), pending flows, stored credentials | v0.20.0 |
| INC-31 | `connect.*` actions and `/api/connect` routes | v0.20.0 |
| INC-32 | Dashboard Connect dialog | v0.20.0 |
| INC-33 | Threads OAuth | v0.21.0 |
| INC-34 | Nostr remote signer (NIP-44, NIP-46) | v0.21.0 |
| INC-35 | Bluesky atproto OAuth (PAR, PKCE, DPoP), callback page | v0.21.0 |

## Why the milestone existed

Connecting a platform meant pasting tokens or keys into `.env`, or typing a
recovery phrase into the CLI. M28 is Phase 3 of
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md`: every API platform except
the Buffer ones (X, LinkedIn, Facebook) now connects from the dashboard or CLI
without a pasted secret.

## Acceptance (results at closure)

- Connect status per platform, readable by agents; start and finish operator
  only (`test_connect.py`).
- Lens and Farcaster wallet signing, Mastodon and Threads OAuth codes, Bluesky
  OAuth with DPoP, Nostr bunker and QR: each stores its credential only after
  its checks pass, and an `.env` value wins (`test_connect.py`,
  `test_bluesky_oauth.py`, `test_nip46.py`).
- NIP-44 matches the reference vectors byte for byte (`test_nip44.py`).
- The dialog drives every method (`test_connect_dialog.py`, routes tests).
- `just verify` green at each slice (latest: 1606 unit + ai, 2 simulation,
  19 integration, 44 e2e).

## Caveats carried forward

- Nothing was tried against the live services; one real connect per platform
  with the operator's accounts is the remaining check.
- A Nostr signer app must be reachable (or auto-approve) when the scheduler
  posts.
- Bluesky treats a local app as a loopback development client; its refresh
  tokens are limited (about two weeks), so Bluesky may need reconnecting.

## Artifacts retired

None (the paste paths stay as fallbacks).
