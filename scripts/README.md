# `scripts/`

- `launch_agent.py`: install or remove the macOS LaunchAgent (`just install-agent`).
- `checks/scope_gate.py`: fail when a changed path is outside a declared scope
  (`just graph-scope-check`).
- `checks/skeleton.py`: regenerate (or `--check`) the code map in
  `docs/skeletons/` (`just skeleton`; `just check` runs the check).
- `checks/bench_hot_paths.py`: time the dashboard's hot read paths on a
  synthetic database (`just bench`).
- `db/`: one-off data scripts (`migration_001.py`, `import_mention_registry.py`,
  `update_brand_handles_2026_12_15.py`). Schema changes go in
  `src/autonomedia/core/migrations.py`, not here.
