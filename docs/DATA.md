# AUTONOMEDIA — DATA.md

# DATABASE PHILOSOPHY

SQLite is the canonical data layer: one local file, no server, no network on a
read path. Schema changes are numbered migrations in `src/autonomedia/core/migrations.py`,
recorded in `PRAGMA user_version`. `init_db()` (run on every start) applies only the
missing ones and refuses a database newer than the code. v1 is the baseline:
`INIT_SCHEMA` in `src/autonomedia/core/database/schema.py` plus the legacy in-place upgrades,
which every pre-versioning file (`user_version` 0) passes through unchanged in content.

To change the schema: append `Migration(LATEST + 1, ...)`, never edit a released one,
and add `tests/fixtures/schema/v<N>.sql` from a fresh database (the snapshot test fails
until you do).

# BACKUPS

Verified copies (`VACUUM INTO`, then `integrity_check`) in `backups/` next to the
database, named `autonomedia-<UTC time>-<reason>.db`. Taken before any migration of a
database that holds data, before every restore, daily while the app runs (when the
newest is older than 20 h), and on demand. The newest `backups_keep` (Settings,
default 14) are kept. `/api/health` reports `db: failed` when `PRAGMA quick_check`
finds damage.

The database supports scheduling, per-platform drafts, connection state, compose
attempts and bounded publish attempts. There is no analytics table: analytics is
not implemented.

---

# LOCAL SETUP

No server to start. The path comes from settings (`AUTONOMEDIA_DB_PATH`), and
tests point it at a throwaway file.

```bash
uv run autonomedia-ideas init-db
```

Inspection:
```bash
uv run python -c "import sqlite3,sys;c=sqlite3.connect(sys.argv[1]);print([r[0] for r in c.execute(\"select name from sqlite_master where type='table'\")])" runtime/autonomedia.db
```

---

# TABLES

## ideas

One row per idea. `platforms` and `verification_status` are JSON encoded as
text; `verification_status` is `{"<platform>": {"verified": true, "at": "..."}}`.

```sql
CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'idea',
    status TEXT NOT NULL DEFAULT 'pending_rewrite',
    base_content TEXT,
    source_idea TEXT,
    link_url TEXT,
    batch_id TEXT,
    hashtags TEXT DEFAULT '[]',
    mentions TEXT DEFAULT '{}',
    ai_rewrites TEXT DEFAULT '[]',
    prepared_content TEXT DEFAULT '{}',
    platforms TEXT DEFAULT '[]',
    scheduled_at TIMESTAMP,
    attempt_count INTEGER DEFAULT 0,
    last_attempt_at TIMESTAMP,
    lifetime_days REAL,
    error_log TEXT,
    metadata TEXT DEFAULT '{}',
    verification_status TEXT DEFAULT '{}',
    approved_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    cooldown_hours REAL DEFAULT 168,
    lifetime_days REAL,
    paused_at TIMESTAMP,
    kind TEXT NOT NULL DEFAULT 'one_shot'      -- v3: one_shot | recurring
        CHECK (kind IN ('one_shot', 'recurring')),
    max_gap_days REAL DEFAULT NULL             -- v3: NULL = recurring_max_gap_days
        CHECK (max_gap_days IS NULL OR max_gap_days > 0),
    archived_at TIMESTAMP                      -- v4: archived, never deleted
    source_topic_id INTEGER                    -- v9: the hot topic it came from
        REFERENCES topics(id) ON DELETE SET NULL
);
```

`kind` (plan D2, schema v3): a `recurring` idea must appear on every platform it
targets at least once per `max_gap_days`, or the `recurring_max_gap_days` setting
(30) when that is empty; `one_shot` promises nothing. The shortest gap stays
`cooldown_hours`. Migration v3 made the exporter types `RefLink` and
`SelfPromotion` recurring (a `schema.migrated` event keeps the count); imports
start them recurring too. Afterwards `kind` is the truth, not `type`. The
registry is `src/autonomedia/core/idea_kind.py`.

`archived_at` (schema v4) archives an idea instead of deleting it (plan D9):
drafts and `post_history` stay; archived ideas leave listings, the queue and
recurring compliance until unarchived. No code path deletes an idea.

`contents.replaces` (schema v5) is the row an edit replaced: each variant is a
line of specs, and a row is live while nothing replaces it. v5 linked every
existing spec to the one before it, so older history keeps its meaning.

`jobs` (schema v6) is the background queue: `kind`, `key` (one queued or
running job per pair), `payload` JSON, `status` (`queued`, `running`, `done`,
`failed`), `run_after`, `attempts`, `last_error`, `created_at`, `finished_at`.
Kinds: `rewrite` (the reserve), `refresh`, `research`, `engagement`, `observe`
and `confidence` (`worker.KINDS`).

`texts` (schema v20) holds the shared texts: `id`, `idea_id`, `size` (`short`
or `long`), `body` with its brand tokens, `source` (the idea's text it was
written from), `provider`, `model`, `origin`, `created_at`. `contents.text_id`
names the text a draft was made from; `NULL` means the platform's own wording.
Rows never change: an edit is a new text. Older drafts have no `text_id`.

`contents.pinned_at` (schema v23) is the time the operator set for an approved draft
(UTC, M40); `NULL` means its rhythm decides. It stays after posting as history.

`campaigns` (schema v22): `id`, `name`, `created_at`. `ideas.campaign_id` names an
idea's campaign (M38); `NULL` means it is on its own. Campaign rows are never
deleted, so an undo can always put an idea back. Hidden offers are the runtime
flag `campaign_offers_hidden`.

`contents.refreshes` (schema v21) is set on a refreshed text (M36S3): the posted
draft it follows. A row that replaces a refresh keeps it. `NULL` on every other
draft.

`contents.rejected_at` (schema v7) marks a draft rejected in review: kept,
unapproved, read as `archived`, outside the queue and the reserve count.
Approving it, or switching its platform on, clears the mark; the bulk
"approve latest" leaves a rejected row alone and returns it under `rejected`.

`approved_at` (on `contents` and `ideas`) is written in SQLite's
`CURRENT_TIMESTAMP` format, `YYYY-MM-DD HH:MM:SS` in UTC, like every other
timestamp column the database writes itself. Schema v11 rewrote the older
ISO-8601 values into that format.

Status values are the canonical constants in `src/autonomedia/core/status.py`
(`pending_rewrite` → `ready_to_post` → `publishing` → `published` /
`needs_review` / `needs_auth` / `failed`; `rewriting`, `prepared` and `posted`
remain in the vocabulary but no runtime path writes them). `verifications` are a
JSON column here, not a table. `paused_at` pauses every draft of an idea;
`connections.paused_at` pauses one platform globally.

A content row's lifecycle state is derived, never stored: `content_state()` in
`src/autonomedia/core/content_state.py` reads `approved_at`, the three pause scopes, whether
a newer spec exists, the published count and the last `post_history` status for the row
(`CONTENT_FACT_COLUMNS` in `database.py`), plus the scheduler's eligibility.

Draft approval is authoritative in `contents.approved_at`; the legacy
`ideas.approved_at` remains readable for older rows. `claim_content_for_publish`
atomically requires an approved, unpaused content row and an unpaused idea and
platform. `attempt_count` belongs to the compose path only; no publish path
increments it, and a successful publish resets it to 0.

---

## research_runs, research_items, topics (schema v9)

Hot-topic research (plan Phase 7). One `research_runs` row per click: `status`
`queued` → `running` → `done` | `partial` (a source failed) | `failed`; `method`
is `model` or `code` (how items were grouped); `source_stats` is JSON with each
source's item count or error, the duplicate count and topics the grounding rule
dropped. `research_items` keeps one row per fetched item: `source`, `url` (as the
feed gave it; Google News links stay Google redirects), `title`, `snippet` (the
feed's own short text, at most 280 characters, never an article body),
`published_at`, `signal` (points, searches or uses, when the source has one),
`rank`, and `dup_of` pointing at the item it repeats. `topics` holds `title`,
`context`, `tags`, `item_ids` (the cited kept items), `brand_keys` and `idea_ids`
(matched in code), in `position` order. Deleting a run cascades to its items and
topics; an idea that used a topic keeps living with `source_topic_id` NULL.

## connections

Session-plane state, one row per platform. Since P2.1 `status` + `last_check`
hold the newest *definite probe verdict* (`green` = live, `expired` = refused)
and when it was taken; connect writes them too. `core/sessions.session_state()`
compares that with `session.json` `verified_at` and the newer one wins; a row
without `last_check` (the migration seed) is not a verification.

```sql
CREATE TABLE IF NOT EXISTS connections (
    platform TEXT PRIMARY KEY,
    profile_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'uninitialized',
    last_check TEXT,
    paused_at TIMESTAMP
);
```

`GET /api/connections` returns, per platform, `status` (`green` / `stale` /
`expired` / `uninitialized`), `state_reason`, `state_source` (`connect` or
`probe`), `age_hours`, `handle` and `verified_at` (the newest verification),
all from `session_state()`.

---

## contents

One draft per (idea, platform, spec). An operator edit appends a new row with an
incremented `spec_id`; earlier rows are never mutated, so every draft stays
traceable. `provider='freellmapi'` plus the gateway's resolved model for a
model-written draft, or `provider='template'`, `model='v1'` when
`AUTONOMEDIA_LLM=off`; the stored row is never rewritten.

`approved_at` and `paused_at` are per draft. Approval writes only the named row;
approving a second spec for the same (idea, platform) does not clear the first,
so two specs can both be approved. An edit appends a fresh unapproved row and
clears earlier approvals for that (idea, platform), so approval always names the
exact text to publish. Pausing preserves `approved_at`; resume only makes an
approved row eligible again.

```sql
CREATE TABLE IF NOT EXISTS contents (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    spec_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    body TEXT NOT NULL,
    approved_at TIMESTAMP,
    paused_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(idea_id, platform, spec_id)
);
```

---

## brands

One row per brand and one handle per brand/platform. `key` is the token suffix
written as `{{brand:<key>}}` in an idea body and is case-insensitive. A known
brand resolves to the target platform's stored handle when present; if that
handle is absent, the token becomes `hashtag`, the operator-editable baseline
stored on the row. A blank or omitted baseline is derived from `display_name`
with non-alphanumeric/underscore characters removed and a leading `#` added.
Archived brands are retained so already-stored drafts keep resolving; the picker
and coverage report list active brands only. `checked_at` moves only when an
operator re-checks the row; no request verifies a profile URL. `stale` is
derived from `BRAND_STALE_DAYS` (default 90) and never stored.

```sql
CREATE TABLE IF NOT EXISTS brands (
    key TEXT PRIMARY KEY COLLATE NOCASE,
    display_name TEXT NOT NULL,
    hashtag TEXT NOT NULL DEFAULT '',
    checked_at TIMESTAMP,
    archived_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS brand_handles (
    brand_key TEXT NOT NULL COLLATE NOCASE,
    platform TEXT NOT NULL,
    username TEXT NOT NULL,
    profile_url TEXT,
    PRIMARY KEY (brand_key, platform)
);
```

`profile_url` is displayed, never sent to a rewrite model. The legacy
`src/autonomedia/content/mention_registry.json` is imported once by
`uv run python -m scripts.db.import_mention_registry`; existing rows are never
overwritten and `twitter` folds onto `x`.

---

## post_history

Attempt log: one row per platform and attempt. `content_id` links an attempt to
the draft that was typed into the composer. The compose path writes
`status='composed'` or `status='failed'` with `error_log`. The publish path writes
`status='attempting'` before the browser launches, then closes the row as
`published`, `needs_review` or `needs_auth`; a published row stores
`published_url`, `observed_text`, `evidence_path` and `last_posted_at`.

Indexes: by content (`ix_post_history_content`) and by idea × platform
(`ix_post_history_pair`) since schema v8, and by platform, status and time
(`ix_post_history_platform`, schema v12) for engagement reads and first-post
checks.

A partial unique index enforces at most one `published` row per idea/platform:

```sql
CREATE UNIQUE INDEX IF NOT EXISTS ux_post_history_published
ON post_history(idea_id, platform) WHERE status = 'published';
```

The old table-level `UNIQUE(idea_id, platform)` is rebuilt away on migration so
failed and composed attempts can still accumulate.

```sql
CREATE TABLE IF NOT EXISTS post_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idea_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    status TEXT NOT NULL,
    error_log TEXT,
    published_url TEXT,
    execution_duration REAL,
    last_posted_at TIMESTAMP,
    content_id TEXT,
    observed_text TEXT,
    evidence_path TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    external_id TEXT  -- schema v10
);
```

`external_id` (schema v10) is the platform's own id for a post published
through an API (Mastodon status id, Bluesky `at://` URI, Threads media id,
Buffer post id); engagement reads use it.

---

## post_metrics, inbox_items (schema v10)

Engagement read through the official APIs (`src/autonomedia/engagement/`).
`post_metrics` holds the newest reading per published attempt (`history_id`
→ `post_history.id`): `likes`, `reposts`, `replies`, `quotes`, `views`
(`NULL` where the platform has no such count) and `fetched_at`.
`inbox_items` holds each reply, mention or quote once per (`platform`,
`external_id`): `kind`, `author`, `author_name`, `text`, `url`, `parent_id`
(the platform id of the account's post it answers), `history_id` when that
post is one of ownwire's, `published_at`, `fetched_at` and `read_at`
(`NULL` while unread). The last read per platform is the runtime flag
`engagement_sync:<platform>`.

`notes` (schema v25): `id`, `text` (as typed), `source` (`dashboard`, `cli`, `telegram`),
`created_at`, `edited_at`, `dropped_at`. `ideas.source_note_id` names the note an idea
was made from. Whether a note is open, used or dropped is worked out when reading
(`core/database/notes.py`), never stored. Deleting a note for good clears that column.
`question_id` (schema v26) names the question a note answers.
Schema v32: `text` holds the operator's own words and may be empty when `theirs` holds other
people's, with `theirs_by` (a name) and `theirs_link` (a public post). `whose_open` is 1 until the
operator said whose words a long text holds.

`note_tags` (schema v34): `note_id`, `tag` as the operator spelled it first; compared without case and
accents (`notes.folded`). It goes with its note.

`audiences` (schema v35): `id`, `platform`, `text` (empty: turned off), `saved_at`. Rows are only added; the
newest one of a platform counts, the others are its earlier versions.

`note_messages` (schema v32): `ref` (names a message for good), `note_id`, `words` (what that message
said, so that a correction changes its own part; empty for the bot's answers). It goes with its note.

`questions` (schema v26): `id`, `kind` (`note`, `gap`, `opinion`), `subject_type` and
`subject_id` (what it is about), `text`, `language`, `status` (`open`, `answered`,
`skipped`, `expired`; one open at most), `asked_at`, `later_until`, `closed_at`, and
`parent_id` (a follow-up's first question; its subject is the note, and `note_chars` how
long that was before the answer was added; schema v27). `kind` is also `reply`, `reaction`
(subject: a `post_history` id) or `follow_up`. `ideas.right_away` (schema v33) is 1 for a
one-shot idea that is not spread over a week. `ideas.post_language` (schema v27) is `en`,
`tr` or empty: as the text.

`site_posts` (schema v28): the posts of the operator's website, by `name`: `url`, `text_url`,
`title`, `description`, `lang`, `date` (a year, a month or a day), `section`, `series`, `tags`
(JSON), `image`, `translation`, `shareable`, `seen_at` (last read that listed it) and `gone_at`
(it left the list; rows are never deleted). Whether a post is shared follows from
`ideas.link_url`. `categories` (JSON, v30) stays empty while the site's list does not name them.
The runtime flag `site_read` holds the last read.

`articles` (schema v29): `id`, `source_note_id` (the note it was made from),
`agents_may_read`, `created_at`, `archived_at`; since v30 `approved_version`, `approved_at` and
`approved_hash` (the file without its date). It is approved while `approved_version` is the newest.
`article_versions`: every saved text by
`article_id` and `number`: `name`, `title`, `description`, `lang`, `section`, `series`,
`translation_of`, `image`, `categories` and `tags` (JSON), `body` (Markdown), `origin` (who
saved it) and `saved_at`. The highest number is the article; no text is stored twice. A note
with a live article is *used*, as with an idea.

`article_posts` (schema v31): how far an article is on its way to the website, one row per
`article_id`: `version`, `repository`, `branch`, `path`, `file_sha` (Git's hash of the approved file),
`url`, `started_at`, `step_at` (when the current step began), then what each step reached: `commit_sha`,
`pull_number`, `pull_url`, `merged_at`, `published_at`; `stuck_at` or `ended_at` with `reason`; `note`,
`removal_url`. The state follows from the times: publishing, stuck, ended, published.

`muted_senders` (schema v24): `platform`, `author` (compared without case) and
`muted_at`: senders the operator hid in the Inbox. Their items stay in
`inbox_items` and are still collected; they are left out when reading.

---

## events

The event log (schema v2; it replaced the never-written `posting_logs`). One
append-only row per thing the runtime did or decided; the History page, left panel,
alerts and stats read it. Owned by `core/events.py`.

- `kind` comes from the closed registry `events.KINDS`; recording an unregistered
  kind raises, and `tests/unit/test_events.py` fails when source code names one.
- `level` (`info` / `warning` / `error`) is copied from the kind at write time, so
  alerts filter on one column.
- `ts` is UTC ISO-8601 with milliseconds. `data` is a JSON object.
- Publish events (`publish.claimed`, `publish.published`, `publish.failed`,
  `publish.needs_auth`, `publish.needs_review`, `publish.interrupted`) and the
  halt (`scheduler.halted`, `scheduler.resumed`) commit in the same transaction
  as the `post_history` or `runtime_flags` change they describe.
- `scheduler.passed_over` (a tick's publish was refused or skipped; the row
  steps aside for an hour), `scheduler.tick_failed` (a tick crashed; the loop
  goes on) and `draft.failed` (draft generation failed) make those outcomes
  visible instead of only logging them.
- `scheduler.decision` and `probe.changed` are written only when they differ from
  the previous one, so a dry or blocked loop does not add a row every tick.
- Retention (daily, `core/retention.py`): rows older than `events_days` (365) are
  appended to `storage/archive/events/events-YYYY-MM.jsonl.gz`, then deleted. Read
  an archive with `gzip -dc <file> | jq`.

```sql
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    level TEXT NOT NULL,
    platform TEXT,
    idea_id TEXT,
    content_id TEXT,
    attempt_id INTEGER,          -- post_history.id of the publish attempt
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX events_ts ON events (ts);
CREATE INDEX events_kind_ts ON events (kind, ts);
CREATE INDEX events_platform_ts ON events (platform, ts);
```

---

## session.json (on disk, not a table)

`runtime/browser_profiles/<platform>/session.json` holds
`{platform, handle, verified_at, fingerprint, last_check}` and no secret (the
stored fingerprint records what connect used; every launch presents the host's
current one, see SPEC INV-21):
cookies live in the browser profile, never in this file. Its `verified_at` is
the connect-time verification; `core/sessions.session_state()` weighs it against
the last probe on `connections` (see above).

---

# RETIRED TABLES

`platform_health` (health/token model), `browser_sessions`, the Postgres
`content` table and the `platforms.is_paused` flag are gone. Connection state now
lives in `connections` + `session.json`; pause/resume lives in `contents`,
`ideas.paused_at` and `connections.paused_at`.

---

# CONTENT INGESTION STRATEGY

Initial sources:
* `POST /api/ideas` from the dashboard's Ideas view (topic, base content, platforms)
* `just create-idea "Topic" "Base content" "mastodon"` for scripted capture
* `uv run autonomedia-ideas import export.csv --batch <id>` for an exported
  backlog. Stable ids come from the CSV id or a topic hash; links, hashtags and
  mentions are extracted into their columns. Re-import leaves existing rows and
  drafts untouched.

Refinement sources:
* `PUT /api/contents/{idea_id}/{platform}` appends an operator-edited draft row;
  the earlier row is never mutated.
* `uv run autonomedia-ideas generate` fills only missing (idea, platform) rows
  with the model or the verbatim template; a second run creates nothing.
* `latest_content(idea_id, platform)` is what the scheduler types, and what the
  publish path sends verbatim, so editing a draft is the way to change both.

Future source:
* External capture endpoints (browser extensions) writing the `ideas` table
* Ingestion pipelines from notes or RSS

---

# TRACKING STRATEGY

Every platform should receive:
* unique UTM parameters
* per-platform analytics attribution

Example:
```text
?utm_source=x
?utm_source=linkedin
```

---

# ANALYTICS PHILOSOPHY

Analytics is an operational feedback engine, not vanity charts.

Track Operational Metrics:
* publish success/failure rates
* session health status
* token cost efficiency
* worker uptime

Track Content Performance:
* which AI rewrites were approved
* platform underperformance
* scheduling quality

Future analytics may include:
* impressions
* engagement (likes, shares) post-publish

---

# STORAGE POLICY

All screenshots stored locally.

Recommended structure:
```text
storage/screenshots/
```

All logs stored locally.

Recommended structure:
```text
storage/logs/
```

---

# FAILURE OBSERVABILITY

Every failure must include:
* structured log
* screenshot
* platform metadata
* error details

No silent failures allowed.