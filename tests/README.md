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

`fake_github.py` is GitHub in memory for publishing an article; `fake_site_app.py` runs the
dashboard with it, for the browser tests and for a look by hand.

`unit/test_characterization.py` pins current behaviour (goldens in
`fixtures/characterization/`). After an intended change, regenerate with
`CHARACTERIZATION_UPDATE=1` and review the diff.

## Disk space

Tests write throwaway databases (with their `-wal`/`-shm` files), backups and
browser profiles under pytest's temp folder (`$TMPDIR/pytest-of-$USER/`).
Measured on 2026-12-19:

- `unit/` + `ai/`: about 150 MB per run (some 870 database files).
- `simulation/`: under 1 MB.
- `integration/` and `e2e/`: not measured. They add Chromium profiles per
  test and, for e2e, one server database in `runtime/tmp/e2e-<port>.db`,
  which the session fixture deletes afterwards. `just test-e2e` also runs
  `playwright install chromium`, a few hundred MB the first time.
- `forecast` copies the live database into its own temp folder and deletes
  it when it ends.

`pytest.ini` sets `tmp_path_retention_policy = failed`, so only the temp
folders of failed tests are kept (by default pytest keeps every test's temp
folder for the last three runs). Keep at least 1 GB free for a full
`just verify`, Chromium's first install included. That figure is an estimate,
because the integration and e2e parts were not measured. The ENOSPC seen once
(audit D4) happened with under 3 GB free, while pytest still kept every
temp folder from the last three runs.
