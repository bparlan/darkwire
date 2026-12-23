# `scheduler/`

- `view.py`: `schedule_view()`: every approved draft with its gates (`blocks`),
  state, next due time and rank. Built as gather facts, then evaluate each row,
  then present, then summarize.
- `pacing.py`: repeat intervals, due times, lifetimes, overdue and slack days.
- `pins.py`: posts at a time the operator set; room is kept free for them (M40S1).
- `ranking.py`: who posts next: overdue recurring first, then seeded turn-taking.
- `tick.py`: `run_tick()`: pick the first-ranked eligible row and publish it
  (live mode) or log it (dry mode); three failures in 24 h pause and halt.
  A publish the tick sees rejected or skipped, or a publisher that raises,
  records `scheduler.passed_over`, and the row steps aside for
  `PASS_OVER_HOLD` so the next row can go. Three failed *publish* attempts
  (compose failures do not count) in 24 h pause the draft and halt.
- The view reads those pass-overs back as a timing reason ("stepping aside
  after a refused publish", `next_due` = the hold's end), so the rail,
  `/api/schedule` and the forecast pick what the tick picks. It also blocks
  a draft whose latest attempt is `needs_review` ("last attempt needs
  review"): the post may be live, so only the operator retries it.
- The view applies the preflight's body rules (`content.checks.publish_blocker`:
  empty body, unresolved brand token, stray mentions), so a draft its own
  preflight would refuse is blocked, never ranked.
- `loop.py`: `run_scheduler()` with heartbeat and session checks, and
  `run_standalone()` (the loop without the web app).
- `__main__.py`: `main()`, the `autonomedia-scheduler` entry point.
- `modes.py`: off / dry / live and the global halt.
- `compose.py`: type a stored draft into a composer without submitting.

Tests that replace something the loop calls patch it on `scheduler.loop`.

## Dependency on `publish`

`publish.preflight` reads the schedule view, so `publish` depends on
`scheduler`. The scheduler never imports `publish`: `run_tick`,
`run_scheduler` and `run_standalone` take a `publisher` argument, and the
entry points pass `publish.run_publish` (`web/app.py`, the CLI `scheduler`
command, and `scheduler/__main__.py`). Without one, a live tick records the
decision `no_publisher` and publishes nothing.
`tests/unit/test_platform_lists.py` fails if importing the scheduler imports
`publish`.
