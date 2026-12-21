# `media/`

Images (M32, plan `plans/2026-12-20_IMAGES_PLAN.md`). One image per idea,
the operator's own JPEG, PNG or WebP file.

| Module | Concern |
|---|---|
| `files.py` | `ingest`: decode, turn upright, re-encode without EXIF/XMP/text, 16-bit grey scaled to 8-bit, store by SHA-256 in `settings.media_dir` (beside the database) |
| `fit.py` | `fit(data, limits)`: pure; scale, re-encode and step quality down until a platform's limits hold (PNG only for really transparent images, tried once at full size before JPEG) |
| `limits.py` | `PLATFORM_LIMITS`: bytes, longest edge and types per platform (confirmed per platform in M33/M34) |
| `gate.py` | `IMAGE_PLATFORMS` (Mastodon, Bluesky, Lens since M33, on their API only; every other platform since M34, hosted on Blossom) and `media_blocker` (no approved alt, missing file, no route), used by the schedule view and the publish preflight |
| `alt.py` | `draft_alt`: alt text proposed by the vision model (`freellmapi_vision_model`); never saved here |

Rows live in `core/database/media.py`. A draft copies its idea's image when
it is saved and the image's alt text when it is approved, so what was
approved is what posts. Drafts with an image are never auto-approved.
Removing or swapping an idea's image lists the approved drafts still carrying
the old one (`media.unapprove` takes their approval). A local `path` and AI
alt drafts are for the operator only. Images nothing references are collected
by `core/retention.collect_media` after `MEDIA_GRACE_DAYS`.

Uploads (M33) live in the clients: `publish_with_image` in `apis/mastodon.py`,
`apis/bluesky.py` and `apis/lens.py`, called from `apis.publish(image=)`;
`publish/run.draft_image` builds the `apis.Image` from the draft.

Hosted images (M34): `apis/blossom.py` uploads to the `blossom_server`
setting, signed with the Nostr key (`nostr.signed_event`); Nostr,
Farcaster and Threads post the returned URL, and Buffer copies it into its
own storage first.
