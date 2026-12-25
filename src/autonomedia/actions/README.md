# `actions/`

Typed actions every front end goes through (M26; plan
`plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md`).

| Module | Holds |
|---|---|
| `registry.py` | `Action`, `Param`, `Permission`, `ORIGINS`, `ActionError`, `register`, `run`, `describe` |
| `catalog.py` | the registered actions; each wraps existing code |

- **Permission classes:** `read`, `draft`, `suggest`, `connect`, `approve`,
  `settings`, `brands`, `private` (notes, M41), `articles` (M43). The `agent` origin may use
  `read`, `draft`, `suggest` and `articles`; `chat` also `settings` (not the operator-only settings); the
  `operator` origin may use all.
- **`run(name, params, origin=...)`** checks the class, validates and coerces
  the parameters, calls the function (a coroutine runs with `asyncio.run`: call
  it from sync code or a worker thread), records `action.run` for anything
  that is not a read (`action.refused` for a refused origin), and returns
  plain JSON.
- **Adding an action:** one `Action(...)` in `catalog.py` wrapping an existing
  function, a test in `tests/unit/test_actions.py`, and a row in
  `docs/AGENT_GUIDE.md` (`tests/unit/test_agent_guide.py` fails without it).
- **Front ends:** the CLI's `actions` and `do` (`cli/commands/actions.py`);
  the MCP server (M27) will list the same registry.
