# `scheduler/`

- `view.py`: `schedule_view()`: every approved draft with its gates (`blocks`),
  state, next due time and rank. Built as gather facts, then evaluate each row,
  then present, then summarize.
- `pacing.py`: repeat intervals, due times, lifetimes, overdue and slack days.
- `ranking.py`: who posts next: overdue recurring first, then seeded turn-taking.
- `tick.py`: `run_tick()`: pick the first-ranked eligible row and publish it
  (live mode) or log it (dry mode); three failures in 24 h pause and halt.
- `loop.py`: `run_scheduler()` with heartbeat and session checks; `main()` is
  `autonomedia-scheduler`.
- `modes.py`: off / dry / live and the global halt.
- `compose.py`: type a stored draft into a composer without submitting.

Tests that replace something the loop calls patch it on `scheduler.loop`.
