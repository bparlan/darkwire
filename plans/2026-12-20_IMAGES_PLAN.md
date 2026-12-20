# Plan — Images

Date: 2026-12-20
Status: complete (2026-12-20; M32–M34 shipped, v0.28.0–v0.32.0). The decisions in §2 come from the
operator's grill answers (2026-12-20). Each phase starts on operator
confirmation and becomes a milestone (M32–M34) with its own spec.
Process: lean, as in `2026-12-16_PUBLISHING_PLAN.md`. `just verify` is the
oracle, and each behaviour change gets a test.

## 0. Why

Every Darkwire post is text only. No client uploads media; the only image in
the codebase is the compose evidence screenshot (`web/routers/compose.py`).
Images are among the strongest drivers of reach, and most of Darkwire's
platforms support them natively.

## 1. Design stance

1. **The operator's own files.** Images come from files the operator attaches.
   No generation, no templates in this plan (both stay open for later, §6).
2. **What was approved is what posts.** An image is part of the draft: changing
   it is an edit, and a failed upload holds the draft rather than posting the
   text alone.
3. **Deterministic fitting.** Code resizes and recompresses one source image
   per platform limit. No per-platform crops.
4. **Privacy by default.** EXIF (including GPS) is always stripped before a file
   leaves the machine.
5. **Operable without AI.** AI only drafts alt text; the operator approves it,
   and manual alt text always works.

## 2. Decisions (grill, 2026-12-20)

| Question | Answer |
| --- | --- |
| Source | Operator's own files |
| Per platform | One image, auto-fitted to each platform's limits |
| Count | One image per idea |
| Scope | Still images: JPEG, PNG, WebP. No GIF or video |
| Public hosting | A Nostr Blossom server: one setting with a public default |
| X / LinkedIn / Facebook | Buffer route only; browser-route drafts with an image are held with a reason |
| Alt text | AI drafts through the existing gateway, operator approves; required before approval |
| Upload failure | Hold the draft (needs_review with the reason) and retry; never post text alone |
| Auto-approve | Never for drafts with an image (M31 delegation excludes them) |

## 3. Platform routes

To verify in each milestone's spec against the platform docs; figures are from
2026 web sources and may be out of date.

| Platform | Route | Known limit |
| --- | --- | --- |
| Mastodon | Native: `POST /api/v2/media`, then `media_ids` | Read from the instance's `/api/v2/instance` (commonly 16 MB) |
| Bluesky | Native: `uploadBlob`, `app.bsky.embed.images` with alt | 2 MB per image (raised from 1 MB in 2026, to confirm) |
| Lens | Native: Grove upload, `image()` metadata | To confirm |
| Threads | Public URL: `image_url` on the container | JPEG/PNG, 8 MB, ≥320 px wide |
| Farcaster | Public URL: embed in the Neynar cast (no Neynar upload endpoint found) | Casts can't be edited, so the URL must last |
| Nostr | Public URL: Blossom upload signed with the operator's key, `imeta` tag (NIP-92) | Server-defined |
| X / LinkedIn / Facebook | Buffer, with the image as a public URL | Buffer's limits, to confirm |

Blossom is the one public host: the same URL serves Threads, Farcaster, Nostr
and Buffer.

## 4. Phases

### M32 — Attach, store, fit, alt text

- Schema v17: a `media` table (id, sha256, stored path, mime, width, height,
  bytes, alt text, alt-text origin, created_at) and `ideas.media_id`.
- Files are copied into `runtime/media/` by content hash, with EXIF stripped.
  New dependency: Pillow.
- `media/fit.py`: a pure function from an image and a platform's limits to a
  fitted variant (cached by hash and platform).
- Actions: `media.attach`, `media.detach`, `media.set_alt`, `media.draft_alt`
  (AI, operator confirms). Dashboard: attach on the idea, a preview with alt
  text in Review, and approval blocked while alt text is empty.
- A publish gate: a draft with an image is held with the reason "images not
  yet supported on <platform>" until that platform's route ships. Nothing
  posts without its image.
- Delegation: drafts with an image are excluded from auto-approve.
- Alt-text drafting through `ai/freellmapi` if the gateway serves a vision
  model; otherwise the button is hidden and alt text is manual.

### M33 — Native upload (Mastodon, Bluesky, Lens)

- An upload step per client in `apis/`, run in the publish path before the
  post; a failure is a hold with the reason, and retries are idempotent (the
  upload result is cached by hash per platform).
- Mastodon reads its limits from the instance at verify time.
- The gate from M32 lifts for these three platforms.

### M34 — Public host (Blossom) for Threads, Farcaster, Nostr, Buffer

- `apis/blossom.py`: BUD-02 upload signed with the Nostr key or bunker, the
  server URL a setting with a well-known default, and a check on connect.
- Threads `image_url`, a Farcaster embed, a Nostr `imeta` tag, and Buffer's
  media field all use the Blossom URL.
- Browser-route drafts for X, LinkedIn and Facebook stay held when they carry
  an image.
- The gate lifts for these platforms; the plan closes.

## 5. Tests

Tests never reach real platforms or hosts (`tests/conftest.py` guards). Each
upload route gets a fake transport test. EXIF stripping, fitting and the hold
rules are pure-function tests. One e2e test covers attach → alt text → approve.

## 6. Later (not in this plan)

- Up to 4 images per post, GIF, and video (its own milestone).
- Branded text cards rendered by code (Pillow, local).
- AI image generation (a FLUX or gpt-image provider, about $0.003–0.05 an image).
- Mirroring Blossom uploads to a second server (BUD-04).
- Images on the browser route (Playwright `set_input_files`).

## 7. Status log

- 2026-12-20: drafted from the grill answers.
- 2026-12-20: approved by the operator. M32 starts on "start M32".
- 2026-12-20: M32S1 shipped (v0.28.0): schema v17, ingest and fit, alt text, image check, holds, actions and routes.
- 2026-12-20: M32S2 shipped (v0.29.0): dashboard Image section, alt-text editor, review thumbnails. M32 closed.
- 2026-12-20: M33 shipped (v0.30.0): native upload on Mastodon, Bluesky and Lens. M33 closed.
- 2026-12-20: M34S1 shipped (v0.31.0): Blossom client, Nostr and Farcaster images. M34 split: M34S2 takes Threads and Buffer (Buffer needs its own upload step and the `assets:write` scope).
- 2026-12-20: M34S2 shipped (v0.32.0): Threads and Buffer images. M34 closed; the plan is complete.
