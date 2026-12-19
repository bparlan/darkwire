# `scheduler/`

- `view.py`: `schedule_view()`: every approved draft with its gates (`blocks`),
  state, next due time and rank. Built as gather facts, then evaluate each row,
  then present, then summarize.
- `pacing.py`: repeat intervals, due times, lifetimes, overdue and slack days.
- `ranking.py`: who posts next: overdue recurring first, then seeded turn-taking.
- `tick.py`: `run_tick()`: pick the first-ranked eligible row and publish it
  (live mode) or log it (dry mode); three failures in 24 h pause and halt.
  A publish the tick sees rejected or skipped records `scheduler.passed_over`,
  and the row steps aside for `PASS_OVER_HOLD` so the next row can go.
- The view applies the preflight's body rules (`content.checks.publish_blocker`:
  empty body, unresolved brand token, stray mentions), so a draft its own
  preflight would refuse is blocked, never ranked.
- `loop.py`: `run_scheduler()` with heartbeat and session checks; `main()` is
  `autonomedia-scheduler`.
- `modes.py`: off / dry / live and the global halt.
- `compose.py`: type a stored draft into a composer without submitting.

Tests that replace something the loop calls patch it on `scheduler.loop`.

## Dependency on `publish`

`publish.preflight` reads the schedule view, and `tick.run_tick` publishes
through `publish.run_publish`. That one back-edge is imported lazily inside
`run_tick` (or replaced by its `publisher` argument), so importing
`autonomedia.scheduler` never imports `autonomedia.publish`. Keep it that
way: never import `publish` at module level here.
