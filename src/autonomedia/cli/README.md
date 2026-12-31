# `cli/`

`autonomedia-ideas` (`main.py`). Each command lives in `commands/<area>.py` with
its handler (`cmd_*`) and an `add_<command>(subparsers)` that registers its
arguments. `main.COMMANDS` lists them in `--help` order.

Areas: `ideas`, `review`, `schedule`, `publishing`, `platforms`, `apis`
(interactive Farcaster and Lens sign-in), `research`, `service` (setup, start, stop, status: one JSON answer each), `ops`.
