# `core/`

Shared runtime state. Nothing here talks to a platform.

- `database/`: SQLite storage, split by table (see its README).
- `config/`: settings (`settings.py`), the settings registry with saved > env > default
  resolution (`registry.py`), and the platform table (`platforms.py`).
- `migrations.py`: numbered schema migrations in `PRAGMA user_version`; a database
  that already holds data is backed up (and the backup verified) before migrating.
- `events.py`: the append-only event log; every kind is registered in `KINDS`.
- `jobs.py`: the durable job queue the worker drains.
- `sessions.py`: one session truth per platform (browser or API).
- `backup.py`, `retention.py`: daily verified backups and bounded history.
- `first_post.py`: the supervised first post gate per platform.
- `content_state.py`, `idea_kind.py`, `status.py`, `windows.py`: vocabularies and rules.
- `timeutil.py`: timestamp parsing, the operator's zone, heartbeat staleness, the
  rolling day the caps count (`in_rolling_day`) and `daily_due` for backup and retention.
- `wording.py`: when two posts have the same words (spacing, case, `#ad` aside).
- `targets.py`: `idea_targets`, an idea's JSON `platforms` column as a list.
- `netutil.py`: public-host and http(s) URL checks for outbound reads (research).
- `platform/`: the browser handler base class and registry (`get_handler`).
- `instance.py`: one scheduler-owning process per database.
- `logging.py`: JSON logs to `storage/logs/` and stderr.
