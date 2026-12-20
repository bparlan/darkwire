# M34 - Closure Record

**Milestone:** M34 - Images Through A Public Host: Blossom
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M34.md`
**Specs:** `docs/specs/M34S1.md`, `docs/specs/M34S2.md`
**Verification:** `docs/verifications/V-M34S1-01.md`, `docs/verifications/V-M34S2-01.md`
**Shipped:** v0.31.0 (M34S1: INC-55, commit `efadb29`), v0.32.0 (M34S2: INC-56)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-55 | Blossom client and setting; Nostr and Farcaster images; hosted hold | v0.31.0 |
| INC-56 | Threads image containers; Buffer asset upload and attach; every platform can post images | v0.32.0 |

## Why the milestone existed

Nostr, Farcaster, Threads and Buffer take images only as public URLs. M34 is
the last phase of `plans/2026-12-20_IMAGES_PLAN.md`; with it the plan closes.

## Acceptance (results at closure)

- Blossom uploads are signed with the Nostr key (kind 24242) and checked
  against their hash (`test_blossom.py`).
- Nostr (`imeta` with alt), Farcaster (embed), Threads (`alt_text`) and
  Buffer (asset, no alt) post images; every failure before the post sends
  nothing.
- Every platform can post a draft's image on its API route; holds name the
  missing route, server or key.
- `just verify` green (see V-M34S2-01).

## Caveats carried forward

- No real image post has been made on any platform yet; the first per
  platform is a live check.
- Hosted images are public and are not deleted with a post.
- Buffer needs `assets:write` and `assets:read` on the API key; alt text does
  not reach X, LinkedIn or Facebook.
- Farcaster has no alt text.

## Artifacts retired

None.
