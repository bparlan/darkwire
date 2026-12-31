# `core/database/`

One shared `sqlite3` connection (WAL) guarded by one re-entrant lock,
`_db_lock` (`connection.py`). Every public function takes the lock, runs its
SQL and commits. If an exception leaves the outermost `with _db_lock:` block
while a transaction is open, the lock rolls it back, so a function that fails
half-way never has its partial writes committed by the next caller.

Timestamps the code writes use `schema._sqlite_now()` (SQLite's
`CURRENT_TIMESTAMP` format). Searches use `schema._like_needle` with
`ESCAPE '\'`, and paging uses `schema._page_clause` (bound, clamped to
`MAX_PAGE_SIZE`).

| Module | Tables / concern |
|---|---|
| `connection.py` | `get_pool`, `close_connection`, `init_db`, `_db_lock` |
| `schema.py` | baseline DDL (`INIT_SCHEMA`), shared column lists, legacy upgrades |
| `ideas.py` | `ideas`: create, edit, targets, approval, archive, status |
| `texts.py` | `texts`: one short and one long wording per idea, shared by platforms (M36) |
| `audiences.py` | `audiences`: who reads each platform, every version kept (M49) |
| `categories.py` | `categories`: shared rhythm, platforms, `#ad` rule; writes the rhythm to the ideas that follow (M35) |
| `contents.py` | `contents` (drafts): save, list, approve, reject, pause |
| `post_history.py` | `post_history`: compose and publish rows, retries |
| `publish_attempts.py` | the publish transaction: claim, finish, link, stale attempts |
| `runtime_flags.py` | pauses, halts and runtime flags |
| `settings_store.py` | saved operator settings |
| `connections.py` | per-platform connection rows |
| `scheduling.py` | `schedule_snapshot`, the read the scheduler view is built from |
| `brands.py` | the Brand Ledger |
| `media.py` | `media`: stored images, alt text, an idea's image (M32) |
| `notes.py` | `notes`: private thoughts and their state, worked out from the ideas made of them (M41) |
| `questions.py` | `questions`: asked, answered (as a note), skipped, put off; one open at most (M41S2) |
| `site_posts.py` | `site_posts`: the website's posts, synced from its list; never deleted (M42) |
| `observations.py` | `observed_posts` and `suggestions` (cards): observe reads, card sync, claims (M29) |
| `async_api.py` | `async_*` wrappers (they run the sync function in a worker thread) |

`__init__.py` re-exports every name: import from `autonomedia.core.database`.
Never point a test at `runtime/autonomedia.db`; `tests/conftest.py` isolates it.
