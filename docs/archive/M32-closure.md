# M32 - Closure Record

**Milestone:** M32 - Images: Attach, Store, Fit, Alt Text
**Closed:** 2026-12-20
**Contract:** `docs/milestones/M32.md`
**Specs:** `docs/specs/M32S1.md`, `docs/specs/M32S2.md`
**Verification:** `docs/verifications/V-M32S1-01.md`, `docs/verifications/V-M32S2-01.md`
**Shipped:** v0.28.0 (M32S1: INC-52, commit `479a44f`), v0.29.0 (M32S2: INC-53)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-52 | Schema v17, ingest and fit, alt text, image check, holds, actions and routes | v0.28.0 |
| INC-53 | Dashboard Image section, alt-text editor, review thumbnails | v0.29.0 |

## Why the milestone existed

Every post was text only. M32 is the first phase of
`plans/2026-12-20_IMAGES_PLAN.md`: the operator's own image is attached,
stored without metadata, described, and carried by drafts, before any
platform uploads it (M33, M34).

## Acceptance (results at closure)

- Stored copies carry no EXIF or GPS; one row per distinct image; other
  formats and oversized files are refused (`test_media.py`).
- Drafts copy the idea's image when saved and its alt text when approved;
  no approval, single or bulk, without alt text; never auto-approved.
- Drafts with an image are held in the schedule and refused by the preflight
  on every platform: `IMAGE_PLATFORMS` is empty until M33.
- The dashboard attaches, previews, removes and describes images; Review
  shows the thumbnail and the alt-text editor (`test_images.py`).
- `just verify` green (see V-M32S2-01).

## Caveats carried forward

- Nothing uploads yet: an approved draft with an image waits until its
  platform's route ships (M33 Mastodon, Bluesky, Lens; M34 Threads,
  Farcaster, Nostr, Buffer).
- Platform limits in `media/limits.py` are from 2026 guides; M33 and M34
  confirm them against each platform's docs.
- AI alt text is untested against the operator's gateway; it stays off until
  `freellmapi_vision_model` is set.

## Artifacts retired

None.
