# `publish/`

The one path that posts. `run.run_publish(content_id, trigger)`:

1. `preflight.check_publish_ready`: approval, archived idea, pauses, empty body,
   brand tokens, stray mentions, session, schedule blocks (a draft missing from
   the view is refused; "last attempt needs review" only for the scheduler and
   the CLI), already published, rate limit.
2. A browser publish takes its profile lock (`PROFILE_LOCK_TIMEOUT_SECONDS`,
   else `skipped`); a scheduler publish re-reads the halts and the mode. Then
   `claim_content_for_publish` appends one `attempting` row (a partial unique
   index allows one in flight per draft), refusing an archived idea, a
   published draft (unless `--repost`) and one whose latest attempt needs
   review (unless the operator retries).
3. API platforms post through `autonomedia.apis` with one idempotency key per
   draft; browser platforms go through `browser_flow` (type, click once, prove
   the post by permalink, toast or timeline: the whole text, and a post time
   after the click where the site shows one). A failure before the click is
   `failed` ("nothing was clicked"); after it, `needs_review`.
4. `finish_publish_attempt` records the outcome and evidence, only on an open
   row (`attempting`, or `needs_review` parked by the stale sweep, which it
   records as `publish.unparked`). The sweep parks after
   `STALE_ATTEMPT_MINUTES`, derived from the slowest possible publish.

`permalinks.py` says which URLs prove a post; `errors.py` holds the refusals the
web layer maps to HTTP codes.
