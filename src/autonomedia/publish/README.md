# `publish/`

The one path that posts. `run.run_publish(content_id, trigger)`:

1. `preflight.check_publish_ready`: approval, pauses, empty body, brand tokens,
   stray mentions, session, schedule blocks, already published, rate limit.
2. `claim_content_for_publish` appends one `attempting` row (a partial unique
   index allows one in flight per draft).
3. API platforms post through `autonomedia.apis`; browser platforms go through
   `browser_flow` (type, click once, prove the post by permalink, toast or timeline).
4. `finish_publish_attempt` records the outcome and evidence.

`permalinks.py` says which URLs prove a post; `errors.py` holds the refusals the
web layer maps to HTTP codes.
