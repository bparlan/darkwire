# `tests/`

| Folder | Run with | What |
|---|---|---|
| `unit/` + `ai/` | `just test` | fast, no browser, no network |
| `simulation/` | `just test-sim` | 30 simulated days of the scheduler |
| `integration/` | `uv run python -m pytest tests/integration -q` | the real browser publish path against local copies of the sites |
| `e2e/use_cases/` | `just test-e2e` | Playwright against a throwaway server |
| `fixtures/` | | schema snapshots, rewrite golden master, characterization goldens |

`just verify` runs them all plus lint, format check and mypy.

`conftest.py` keeps every test away from the operator: a temp database, no
`~/.env`, no real platform API or relay, LLM off, windows open.

`unit/test_characterization.py` pins current behaviour (goldens in
`fixtures/characterization/`). After an intended change, regenerate with
`CHARACTERIZATION_UPDATE=1` and review the diff.
