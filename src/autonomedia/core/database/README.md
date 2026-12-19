# `core/database/`

One shared `sqlite3` connection (WAL) guarded by one `RLock` (`connection.py`).
Every public function takes the lock, runs its SQL and commits.

| Module | Tables / concern |
|---|---|
| `connection.py` | `get_pool`, `close_connection`, `init_db`, `_db_lock` |
| `schema.py` | baseline DDL (`INIT_SCHEMA`), shared column lists, legacy upgrades |
| `ideas.py` | `ideas`: create, edit, targets, approval, archive, status |
| `contents.py` | `contents` (drafts): save, list, approve, reject, pause |
| `post_history.py` | `post_history`: compose and publish rows, retries |
| `publish_attempts.py` | the publish transaction: claim, finish, link, stale attempts |
| `runtime_flags.py` | pauses, halts and runtime flags |
| `settings_store.py` | saved operator settings |
| `connections.py` | per-platform connection rows |
| `scheduling.py` | `schedule_snapshot`, the read the scheduler view is built from |
| `brands.py` | the Brand Ledger |
| `async_api.py` | `async_*` wrappers (they run the sync function in a worker thread) |

`__init__.py` re-exports every name: import from `autonomedia.core.database`.
Never point a test at `runtime/autonomedia.db`; `tests/conftest.py` isolates it.
