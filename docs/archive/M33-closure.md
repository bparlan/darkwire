# M33 - Closure Record

**Milestone:** M33 - Images: Native Upload On Mastodon, Bluesky And Lens
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M33.md`
**Specs:** `docs/specs/M33S1.md`
**Verification:** `docs/verifications/V-M33S1-01.md`
**Shipped:** v0.30.0 (M33S1: INC-54)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-54 | Publish path carries the image; Mastodon, Bluesky and Lens upload; holds by route | v0.30.0 |

## Why the milestone existed

M32 stored and described images but no platform could post one. M33 is the
second phase of `plans/2026-12-20_IMAGES_PLAN.md`: the three platforms with
their own upload APIs.

## Acceptance (results at closure)

- Mastodon, Bluesky and Lens upload the fitted image with its alt text before
  posting; a failed upload posts nothing (`test_apis.py`, `test_apis_lens.py`).
- The hold lifts for them on their API and stays, with its reason, on the
  browser route and on every other platform (`test_media.py`).
- `just verify` green (see V-M33S1-01).

## Caveats carried forward

- No real image post has been made yet; the first per platform is a live check.
- Threads, Farcaster, Nostr and Buffer platforms stay held until M34.

## Artifacts retired

None.
