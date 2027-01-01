# AUTONOMEDIA — PLAYBOOK.md

# CURRENT CONTRACT

- Drafts are the schedulable unit. Each `contents` row has its own approval,
  pause state, repeat history and spec id; an idea can hold six.
- Brand handles are explicit. `{{brand:<key>}}` resolves against the
  `brands`/`brand_handles` ledger for the target platform before rewriting and
  rendering; no code path guesses a handle from free text. A known brand without
  a platform handle uses its stored baseline hashtag (derived from the display
  name when blank); an unknown key is stored as
  `⟨unresolved:<key>⟩`, reports a warning, and blocks publish with a `409`.
  Editing a handle never mutates stored drafts: the operator must press
  **Re-render**, which appends a new unapproved spec.
- Approval is explicit per row: `POST /api/contents/{content_id}/approve`. Editing
  a draft appends a new spec row and clears the earlier approval, so the operator
  always approves the exact text that will be typed. Pause removes eligibility
  without clearing approval; resume requires an approved row.
- The scheduler **selects** one approved content at a time. `SCHEDULER_MODE`
  defaults to `off`; `dry` logs the selection; `live` may publish only with
  `PUBLISH_ENABLED=true` and a platform listed in `PUBLISH_PLATFORMS`
  (default: `mastodon`). The switch at the top of Today sets a persisted
  operator override (Off / Rehearsal / Live) without restarting the loop, and
  Halt now blocks scheduling until Clear halt.
- `select_next` applies each content's repeat policy (`cooldown_hours` as a
  pool-stretched floor, `lifetime_days` retirement), daily platform caps,
  platform/global gaps, the 72-hour same-link window, and idea/content/platform
  pauses. The rail renders the same `schedule_view()`, so "what is next and why
  not now" is inspectable without logs.
- `PlatformHandler.compose(content, options)` opens the platform composer, types
  `content` verbatim at human speed, and returns
  `{"status", "content", "platform", "character_count", "observed_text",
  "evidence_path", "text_matches"}`. Handlers do not implement `post()`, and
  nowhere under `src/autonomedia/platforms/` is a publish control clicked.
- Nothing re-formats inside the composer: `src/autonomedia/content/render.py` is
  the only formatter, so the text typed into the platform is the text previewed
  and stored. Handlers call `capture_compose_evidence()`, which reads the
  composer back, screenshots it, and holds it for `COMPOSE_HOLD_SECONDS`
  (default 5) so the operator can inspect it.
- Composing records an attempt in `post_history` (`composed` or `failed` plus the
  draft's `content_id`; on success also `observed_text` and `evidence_path`) and
  leaves the content row unchanged. Nothing is submitted and no publish control
  is clicked. A read-back mismatch only logs a warning; it never retries.
- Publishing requires an approved, unpaused `contents` row. A live tick or the
  explicit endpoint claims the content atomically, writes an `attempting` row,
  types that row, clicks one control, and closes as `published`,
  `needs_review` or `needs_auth`. `published` requires a permalink or a matching
  timeline entry. There is no automatic retry, and publishing never touches
  `attempt_count`. An unproven click halts that platform only (the others keep
  publishing); clear it only after inspecting the screenshot.
- Login state lives only in the persistent browser profile and its
  `session.json`, created by a connect — the dashboard's Platforms page or
  `just connect <platform>`. The runtime reads no API token, logs no cookie, and
  never types into a credential field.
- `autonomedia.__version__` is the only version in the tree; `pyproject.toml`,
  `/api/health`, and the `docs/CHANGELOG.md` heading all derive from it.
- One session truth (`core/sessions.py`, P2.1): `session_state()` takes the
  newest verification of a platform (the login seen at connect, or the last
  probe with a definite answer, stored on `connections`) and answers `green`
  (verified within **Session check interval**, 24 h), `stale` (verified longer
  ago: needs a check, not a reconnect, and does not block the queue), `expired`
  (the platform refused the session: reconnect) or `uninitialized` (connect
  first). The queue, Platforms page, panel, compose and publish all read it; a
  read never launches a browser.
- Checks: the running scheduler re-checks each connected platform once half the
  interval has passed (one headless browser per platform, read-only), a publish
  checks its platform first unless it was verified in the last hour, and the
  Platforms page's **Check** button checks one now. A refused check before a
  publish clicks nothing and halts nothing; the platform turns red until you
  reconnect. Browsers on one profile take turns inside the process.
- A real liveness check is explicit: `just health` (or
  `POST /api/connections/health`) launches each connected profile headless, four
  at a time, and reads one authenticated-only endpoint with that profile's own
  cookies (`200` -> `live`, a login redirect -> `needs refresh`, a blocked
  probe -> `unknown`). Bluesky reads its signed-in shell (session lives in
  IndexedDB); X falls back to its shell because headless requests are refused.
  Nothing is typed, clicked, composed or stored.
- Drafts live in `contents`, one row per (idea, platform, spec id). An operator
  edit appends a new spec row; earlier rows are never mutated.

# OPERATOR QUICKSTART — IMPORT, REVIEW, COMPOSE

Configuration lives in `.env` at the repo root. Copy the example once:

```bash
uv sync
uv run playwright install chromium   # after every Playwright upgrade, too
cp .env.example .env
```

Run the first draft end to end:

```bash
# 1. Create the database (default runtime/autonomedia.db)
just init-db

# 2. Import an exported backlog and fill every missing draft
uv run python -m scripts.db.import_mention_registry   # optional: one-time legacy handles
uv run autonomedia-ideas import export.csv --batch example-2026-12-13
uv run autonomedia-ideas generate

# 3. Connect once; a headed browser opens so you can sign in yourself. On
#    success it writes runtime/browser_profiles/<platform>/session.json and the
#    rail dot turns green. `just revoke <platform>` wipes it again. The window
#    waits 15 minutes, long enough for a password plus a 2FA code; for more,
#    run `uv run autonomedia-ideas connect <platform> --wait-seconds <n>`.
just connect mastodon

# 4. Review and approve in the rail, or approve one content id directly
curl -s -X POST http://localhost:8000/api/contents/<content-id>/approve

# 5. Inspect the queue, then type one draft without submitting
uv run autonomedia-ideas schedule --json
just compose-one-shot <idea-id> mastodon

# Dashboard + scheduler in one process (a second copy is refused)
just start   # http://127.0.0.1:8000
just install-agent   # optional: start at login
```

## The pages (M37)

| Menu | Tabs |
|---|---|
| **Today** | Overview · Review · Suggestions |
| **Library** | Ideas · Notes · Site posts · All drafts · Topics · Brand Ledger |
| **Calendar** | Week · Scheduler · History · Results |
| **Inbox** | |
| **Setup** | Platforms · Audiences · Categories · Settings |

**Keys:** the letter on a menu button opens that page (**t** Today, **l** Library, **c** Calendar, **i** Inbox, **s** Setup). Shift and the letter on a
tab opens that tab of the page you are on. **n** is a new idea, **h** the chat, **z** takes the last step back. In Review its own keys come first.
No key works while you type.

**Colours:** *Setup → Settings → Theme*.

Where this guide names a page, for example *All drafts* or *Platforms*, it is one
of these tabs. Every tab has an address (`http://127.0.0.1:8000/#review`), so
bookmarks, a reload and the browser's Back button work. `n` or **New idea** in
the left panel starts an idea from any page.

**Today** is the page to leave open:

- **Needs you:** what to do now, most effective first, one card per cause. Its
  button opens the page that fixes it. With nothing to do it says until when.
- **Mode:** *Off*, *Rehearsal* or *Live*, at the top. It is the only switch;
  *Live* asks first and names the first post. Under it stands what keeps live
  mode from posting, if anything does.
- **Next posts:** the next ten of the 7-day forecast. In rehearsal these are
  what would go out. **Pause** on a row holds that post back; it stays approved.
- **Posted in the last 24 hours**, with links.

*Rehearsal* is the scheduler's `dry` mode: it picks posts and posts nothing.

## What does this button do? (M48)

The screen at the foot of the left panel is where ownwire talks to you. It says what just happened (*Kept as a
note. Press z to undo.*). Point at a button, or reach it with the Tab key, and it says what the button does and
whether you can undo it. Otherwise it says how things stand: the mode, and the next post. A running job and an
error also have their own small line below. Every page and dialog is explained; a setting by its own text.

The text is written in fast, letter by letter. If you would rather have it at once, switch on *reduce motion* in the
settings of your computer (Mac: System Settings, Accessibility).

## Find anything (M39)

`Cmd K` (`Ctrl K` on Windows and Linux), or **Find** in the left panel, opens one
field from any page. Type a few letters, press *Enter*:

| Type | Get |
|---|---|
| `review`, `contents`, `ledger` | the page; earlier names work too |
| `grass` | that idea or campaign |
| `pause grass`, `change grass`, `archive grass` | the command, with Undo |
| `linkedin off`, `rehearsal`, `live`, `halt` | the switch; *Live*, halting and turning a platform on still ask |
| `posting windows`, `daily limit` | that setting |

Approving is not in the box: it opens Review, where you see the text.

## Chat (when AI is on)

**Chat** in the left panel, or `h`, opens a drawer beside the page you are on; it
stays while you change pages. *Enter* sends. An answer can take a minute;
after 90 seconds Chat gives up and you ask again. What
it proposes waits in the drawer until you press *Confirm*. *Esc* closes it.

A proposal's title and lines are written by ownwire from the change itself, and
every part of the change is listed; *Chat's reason* is the model's own text. Two
ideas with the same name are told apart by their first words. "An idea that no
longer exists" means the model named an idea ownwire does not have: dismiss it.

## Undo

Pausing, resuming, archiving and approving happen at once. A note at the bottom
says what was done; **Undo** or `z` takes it back. It stays 12 seconds and keeps
the last action only; on Review, `z` undoes the last review step instead. An
approval can be undone until the draft posts. Posting, going live, halting and
disconnecting a platform ask first, because they cannot be taken back this way.

## Reading the left panel

It refreshes every 20 s (paused while the tab is hidden).

- **Needs you:** the first three cards of Today; *+n more* opens the rest.
- **Next:** the mode, the next two posts and the posting time. A halt, or a
  scheduler that is not running, is named here.
- **Platforms:** one icon each: green ready, yellow check, red blocked, grey
  not posting, with today's posts against the daily limit. A click opens its card.
  While publishing is locked all are grey; a line below says how many are connected.
- **Replies:** the two newest new ones; a click opens that one in the Inbox.

The numbers that stood here (*Queue*, *Overdue*, *Runway*) are under **Results**
(Details), past events and problems under **History**. The **screen** at the foot of the left panel
talks to you; its two small lines hold the action you started and how it ended, and
the scheduler with its background work.

The colour of a platform comes from the first rule that matches: grey when
publishing is disabled or the platform is off or paused; red when it is halted,
refused the session or is not connected; green when it was verified within the
check interval; yellow when that is older (it is checked again before a post).

**Turning a platform off.** Each Platforms card has an on/off switch, the same
setting as *Platforms allowed to publish*. Off, ownwire never posts there,
raises no alerts or problems for it and writes no reserve drafts; its sign-in
and drafts stay, and Undo turns it on again. Turning it on asks first, and the scheduler still waits for a
confirmed first post.

## Results

*Calendar → Results* starts with **what worked**: the five best posts of the
period, then every platform and idea with its reactions (likes, reposts, replies
and quotes together) per post. Only posts whose numbers could be read count
toward a rate; a dash means no number, not zero. ownwire reads numbers for
posts of the last `engagement_window_days`, so older posts keep their last ones.

**Details** (or `uv run autonomedia-ideas stats`, `--json` for everything)
answers "how is posting going":

- **Posts** come from the full post history, on local dates (Settings timezone).
- **Outcomes, proof time, probe refusals** come from the event log, so they
  start at the events upgrade (schema v2). *Ambiguous* = needs review or an
  interrupted attempt: each one halted publishing.
- **Fresh / runway**: approved drafts never published, and how many days they
  last at the pace the ideas really go out, at most the daily cap. A low runway
  means approve more drafts.
- **Recurring overdue**: every RefLink or SelfPromotion idea that has not reached
  a platform it targets in 30 days, counted from the approval for a first post. The overdue and runway numbers of `GET /api/rail` are
  the same numbers, limited to publishing platforms.

## Retention

Once a day the running app archives events older than **Keep events for**
(365 days) to `storage/archive/events/` and deletes screenshots older than
**Keep screenshots for** (90 days), keeping every screenshot that proves a
published post. Both are in Settings → Advanced → Maintenance. To see what
would go, or to run it now:

```bash
uv run autonomedia-ideas retention --dry-run
uv run autonomedia-ideas retention
gzip -dc storage/archive/events/events-2026-01.jsonl.gz | jq -c '{ts, kind, platform}'
```

## Where the logs are

- `storage/logs/autonomedia.jsonl`: one JSON object per line from the running
  app or standalone scheduler, uvicorn included. Rotated at
  `AUTONOMEDIA_LOG_MAX_MB` (10) with `AUTONOMEDIA_LOG_BACKUPS` (5) old files
  (`.1` newest); `AUTONOMEDIA_LOG_FILE=off` disables it. Only the process holding
  the instance lock writes it; one-off CLI commands log to stderr.
- `storage/logs/launchd.err.log`: when started at login, warnings, errors and
  crash output only, because launchd never rotates it.
- The `events` table is the record of what happened (publishes, halts,
  decisions); the log file is for debugging how.

```bash
tail -f storage/logs/autonomedia.jsonl | jq -c '{ts, level, logger, message}'
jq -c 'select(.level=="ERROR")' storage/logs/autonomedia.jsonl
```

## Supervised first post per platform (P2.4)

The live scheduler never publishes on a platform until you have watched one
post go out there by hand and confirmed it. This holds even when
`PUBLISH_PLATFORMS` lists the platform. Suggested order: Mastodon (already has a
post), Bluesky, Threads, LinkedIn, Facebook Pages, X. Each Platforms card shows
the checklist; `uv run autonomedia-ideas first-post [platform]` prints it.

1. **Connected**: connect the account.
2. **Checked live**: press **Check**; it must come back green.
3. **Composer check**: run one; the draft is typed and never submitted.
4. **A draft approved**: approve one draft for that platform.
5. **Published with proof**: press **Publish now** on it and wait for the link.
6. **You confirmed it**: open the link, look at the post, press **Confirm first
   post** (or `first-post <platform> --confirm`).

Per-platform notes (read from the live sites, Dec 2026):

- **Bluesky / Threads**: the composer is a dialog behind **New post** /
  **New thread**; the app opens it. After posting the site stays on the feed,
  so the proof link is read from your profile.
- **X**: inline composer; proof from your profile (`/<handle>/status/<id>`).
- **LinkedIn**: **Start a post** opens the editor. The proof link comes from
  the "Post successful · **View post**" notice; failing that, from the post's
  own item on your recent-activity page. A brand-new post there has no link
  until its analytics link appears, and the app never borrows the post
  below it: no link means `needs_review`.
- **Facebook Pages**: posts go to the Page, never your personal feed. The app
  refuses to type while this profile acts as you: press **Connect** for
  Facebook Pages, open your Page in that window, press **Switch Now**, close
  it, then retry. Its live check reads the page shell (a direct request is
  answered with HTTP 400). The proof is the post's timestamp link, below the
  Page header: the app scrolls to the post and hovers the timestamp (Facebook
  fills its address in only on hover); nothing is clicked.
- **Link cards** are built by each platform from the linked page's own tags.
  X shows a card only when the page has `twitter:card` or `og:` meta tags in
  its served HTML; the others fall back to the page `<title>`. A page that
  renders its head with JavaScript gets a bare link on X.
- A composer that cannot be found while the session is live, a read-back that
  differs, or a missing Post button is a plain failure: nothing was clicked,
  nothing is halted. Only a real sign-out or an unproven click halts.

Confirming is recorded (`platform.confirmed`) and stored, so it survives the
event archive. **Withdraw** (or `--undo "why"`) returns the platform to manual
posts only. Until then the queue shows `first post not confirmed` and the panel
shows that platform amber.

## Publishing one approved draft (M21)

Publishing is opt-in. A new copy starts with no platform turned on (`PUBLISH_PLATFORMS=none`);
left out of `.env`, the setting means Mastodon. Add one
platform at a time after its supervised test post, then run the health check
and confirm the platform is `live` before enabling the scheduler.

```bash
# .env
PUBLISH_ENABLED=true
PUBLISH_PLATFORMS=mastodon
PUBLISH_MIN_INTERVAL_SECONDS=30
SCHEDULER_MODE=off   # or dry to watch selection

# Press "Publish now" on the approved text in All drafts, or:
curl -s -X POST http://localhost:8000/api/contents/<content-id>/publish
# Retry explicitly after a failed/unproven attempt:
curl -s -X POST http://localhost:8000/api/contents/<content-id>/retry \
  -H 'content-type: application/json' -d '{"confirm": true}'
```

The response is `202 {"status": "publishing"}` before the browser launches.
Watch the content or `GET /api/ideas/<id>/posts` for the outcome:

| Outcome | Meaning | Operator action |
|---|---|---|
| `published` | Permalink or timeline entry proved the post | None; `published_url` and screenshot are stored |
| `needs_review` | Clicked, but the result could not be proven; that platform halted | Inspect the screenshot/profile, clear its halt, retry explicitly or post manually |
| `needs_auth` | Composer missing (signed out); that platform halted | `just connect <platform>`, clear its halt, retry explicitly |
| `409` before launch | Disabled, unapproved, paused, already claimed, no draft, unresolved brand token, or platform not enabled | Fix the gate; nothing was posted |
| `429` before launch | Inside `PUBLISH_MIN_INTERVAL_SECONDS` | Wait; nothing was posted |

**A draft posts once.** After a published attempt, All drafts shows *Published;
a repeat needs a fresh rewrite* instead of **Publish now**, and the API and
retry route answer `409 already published`. A repeat is a new, approved
rewrite (plan D3). To post the same text again on purpose, use the CLI, which
is the operator's override surface:

```bash
uv run autonomedia-ideas publish --repost <content-id>
```

The scheduler follows the same rule (P3.3): a published variant is *spent* on
its platform and shows `variant spent; a repeat needs a fresh rewrite` in the
queue. For the next repeat, **Edit** or **Re-render** the draft and approve the
new spec; the old one then reads *used*. The new spec still waits out the
idea's cadence, counted from the last post of that idea on that platform.

## The rewrite reserve (P4.1)

Off by default since v0.38.0: the refresh below writes one text when it is
needed. Set *Rewrite reserve* above 0 to have that many spare drafts ready per
recurring idea and platform. The job then fills them, asking the model for wording unlike the
earlier posts. It runs inside the app, at most *Rewrites per hour* (12) model
calls an hour, and only while *AI writing* is on. New variants arrive as
drafts in All drafts; nothing is approved or posted for you.

```bash
uv run autonomedia-ideas reserve          # what is short, hourly use, queued jobs
uv run autonomedia-ideas reserve --run    # write due variants now (calls the model)
```

The `reserve` command names the variants still to write. The first
fill is large (about two per recurring idea and platform) and takes a day or
so at the default rate. A rewrite that fails is retried three times, 10, 20
and 40 minutes apart, then shows as `job.failed` in the event log.

To edit one variant, use **Edit** on that draft: only its own line loses
approval; the other variants keep theirs.

Before a rewrite is stored it must pass four checks (P4.2): the idea's exact
link is in it, no brand token is unresolved, it fits the platform limit, and
its wording is less than 85% similar to every earlier variant of that idea on
that platform (setting *Variant similarity limit*; links, hashtags and
mentions are ignored, since every variant shares them). A rewrite that fails
is dropped, logged as `rewrite.rejected`, and written again later. To see the
checks for any draft:

```bash
uv run autonomedia-ideas checks <content_id>
```

## Setup (M40)

- **Platforms:** one card per platform with everything about it. Besides sign-in
  and the first post: *Posts a day* (the most it may post; 0 means none), *Posts through* (the
  official API or Buffer, or the browser) and *Notes for the model*, which it
  reads when it writes for that platform. A change is saved at once; `z` undoes it.
- **Audiences:** who reads each platform. *Use this* saves the suggestion or your own words; from then on
  that platform gets a text of its own, so Review shows one card more per idea. *Turn off* lets it share
  again. A text that waits already changes only when you ask for a new version. Needs the AI.
- **Categories:** how often each kind of idea posts, and whether it all fits.
- **Settings:** about a dozen everyday ones; the others are under *Advanced*.
  *Find a setting* searches all of them. Changes wait in the bar at the bottom
  until **Save**, also while you look at another tab; **Discard** drops them.
  *Reset* gives one setting back to the environment (`.env`) or its default.

## Posting windows (P5.1)

The scheduler posts only inside the *Posting windows* (Setup → Settings),
read in the *Timezone* setting: by default 09:00–11:00, 13:00–14:00,
18:00–20:00 and 23:00–01:00. **Set the timezone first** (for example
`Europe/Athens` for UTC+2 in winter): with the default `UTC` the windows are
read in UTC. Write `any` to post at any time.

Outside a window the queue shows `outside the posting windows` and the next
due time is when the next window opens. A window missed while the laptop
slept is not made up: when the scheduler wakes it logs `scheduler.woke`
(with how many windows were missed), posts nothing on that pass, and checks
the session again before the next post.

**Irregular times (v0.60.0).** A post does not go out on the dot. Each platform starts up to
*Irregular times* (Setup → Settings → Advanced, 40 minutes) after a window opens, at most half the window, and the
pause between two posts is up to twice its minimum. The minute is worked out from the day and the
platform, so the Calendar shows the real one. A platform that needs more than half of what its windows and
daily cap allow starts when the window opens, as does an idea close to its longest gap.

The rail's *Window* line shows
"open until …" or "opens …". **Publish now** is your call and ignores windows.

## Who posts next (P5.2)

Of the drafts that may post now, a post whose set time has come goes first (see
**The Calendar**). Then the scheduler picks in this order:

1. **Overdue recurring ideas**: a recurring idea that has not appeared on a
   platform within its longest gap (30 days by default), or never has. The
   Scheduler page tags them *owes first post* or *overdue N d*.
2. **Nearly late recurring ideas**: within 3 days of their longest gap, least
   time left first. While one waits, the same idea's other platforms hold its
   link back (*link held for linkedin*), so a busy platform with a one-a-day
   cap cannot leave it to chance.
3. **Turn-taking**: the platform that posted longest ago goes first; inside
   it, ideas follow a shuffle that is new each day but fixed for the day.

The queue lists the eligible drafts first, in that order (*next*, *#2*, …).
Caps, gaps and windows always win: ranking never lets a draft past them (a set
time skips the windows, never caps and gaps).
Each decision in the event log carries its rank and seed.

### The 30-day simulation (P5.3)

`just test-sim` replays a month of the real scheduler on a simulated clock in
about 20 seconds; `just verify` includes it. Run it after any change to
pacing, windows, ranking or the reserve. It found that reserve variants
stretched every idea's cadence to about two months, and that a recurring
idea's repeat interval could outrun its 30-day promise; both are fixed (the
pool counts ideas, and a recurring cadence is capped three days inside its
gap).

## Several texts under one idea

Open the idea and press **+ Add a text**. Write other words, another angle or another language; ownwire writes its posts for the same
platforms, with the same link and rhythm, and they wait in Review. The texts then take turns: each time the idea is due, the one that has
waited longest goes out. *Leave campaign* makes a text an idea of its own again.

## The Calendar (M40)

**Calendar → Week** shows what posts in the next seven days, by posting window;
the arrow turns to the seven after.

- **Move a post:** drag it into another window, or click it and write a day and
  time. It goes out then, before anything else, even outside the windows or
  before its rhythm. `z` undoes the change.
- **The others stay** in their day and window. One that has to give way is named, with its new time.
- **What still counts:** daily limits, gaps between posts, pauses, halts and
  sign-in. If one of them stops a post, *Cannot go out at the set time* says so.
- **Bring something forward:** the approved texts that wait are below the week.
  Drag one up, or press **+** in an empty window.
- **Give it back:** open the post, *Let ownwire choose*.
- **Computer asleep at that time?** It still goes out if you wake it within two
  hours. After that it follows its rhythm again; the Calendar notes the miss.

A set time belongs to one text on one platform. The idea's other texts for that
platform wait until it is out. Its other platforms may also wait longer, because
its link has just been used; do not keep moving the same idea.

## History and the forecast

*Calendar → History* lists what happened, day by day: posts and what went wrong,
halts, and what was decided about ideas and drafts. Many of a kind on one day are
one line. **Technical events** adds the rest: backups, restarts, the laptop
asleep, checks, new rewrites. Errors show either way.

What comes next is in *Calendar → Week* and on Today: the forecast. It runs the
real scheduler on a simulated clock over a throwaway copy of the database, so
nothing is posted and the live data is not changed. It assumes the app runs
throughout, sessions stay as they are, and nothing new is approved; in Rehearsal
it shows what would go out once ownwire is live. It is reused for two minutes.

```bash
uv run autonomedia-ideas forecast            # next 7 days
uv run autonomedia-ideas forecast --days 14
```

## Editing an idea

Open the idea's row and press **Edit idea** to change its topic or base
content. **Insert brand…** puts a `{{brand:key}}` token at the cursor; the
line under it names the brands the text uses and flags tokens no brand has.
Prefer a token to typing `@handle`: the token becomes the brand's handle on
each platform (or its hashtag where you have no handle for it). Saving keeps
the drafts; when the base content changed you are asked whether to redraft
the platforms written from the old text. A redrafted approved draft goes back
to review; nothing is posted.

## Brand use

The **Brand Ledger** page shows how your ideas use each brand: *in N ideas* (by
token) and *typed in N* (a handle typed by hand, which goes out verbatim on
every platform).

* **Typed by hand** lists those ideas. **Use tokens** converts one idea;
  **Use tokens in all** converts every listed idea. Drafts keep their text:
  redraft from the idea's row (or accept the offer after a single
  conversion) to get each platform's own handle. An idea row shows the same
  note with a **Use brand tokens** button.
* A brand with no account on a platform reads **N/A** there: it is never
  tagged on that platform, and its hashtag (the **#** column) stands in.
* **Mentions with no brand** lists typed or imported mentions that match no
  brand; they are never tagged. **Add as brand** starts one with that key.

**Only official accounts are tagged.** A draft may `@` an account only if
the ledger has that handle for that platform. New drafts are corrected as
they are written (another platform's handle is swapped for this one's, a
brand without one becomes its hashtag, an unknown `@name` becomes plain
text), and the imported **Mentions** field goes through the ledger too.
Older drafts that break the rule fail the **mentions** check in Review and
cannot be published: redraft them.

```bash
uv run autonomedia-ideas redraft-strays --dry-run   # list them
uv run autonomedia-ideas redraft-strays             # redraft each exact variant
```

A redraft that comes back as `template` is your idea text rendered verbatim
(the model gateway did not answer); redraft it again later for a rewrite.

## Posting through the official API (Mastodon, Bluesky, Threads, Farcaster, Nostr, Lens, Buffer)

Mastodon, Bluesky and Threads can post through their own official APIs
instead of a browser: within the platforms' rules, faster, and with nothing to
break when a page changes. X, LinkedIn and a Facebook Page can post through
**Buffer**, which posts through each network's official API: the account sees
ordinary Buffer use, and X's paid API costs you nothing.

1. **Mastodon:** on your instance, Preferences → Development → New
   application. Scopes: `read:accounts read:statuses read:notifications
   write:statuses`. Copy *Your access token* into `.env` as
   `MASTODON_ACCESS_TOKEN=`. The instance is `MASTODON_URL`.
2. **Bluesky:** Settings → Privacy and security → App passwords → Add. Put
   `BLUESKY_HANDLE=you.bsky.social` and `BLUESKY_APP_PASSWORD=` in `.env`.
   Never use your account password.
3. **Threads:** at developers.facebook.com create an app with the *Access
   the Threads API* use case and the permissions `threads_basic`,
   `threads_content_publish`, and for engagement `threads_manage_insights`
   and `threads_read_replies`. Under App roles → Roles, add yourself as a
   *Threads Tester*, then accept it in Threads (Settings → Account → Website
   permissions). Generate a token for your account and put it in `.env` as
   `THREADS_ACCESS_TOKEN=`. If it is a one-hour token, also set
   `THREADS_APP_SECRET=` (App settings → Basic → Threads app secret) and
   ownwire exchanges it once for a 60-day token. ownwire refreshes the token
   weekly and keeps the current one in `runtime/api_tokens/threads.json`;
   putting a new token in `.env` replaces it. Threads posts are limited to 500
   characters, 5 links and 250 posts a day.
4. **Farcaster (through Neynar; always the API, there is no browser path):**
   create a free account at dev.neynar.com and put its API key in `.env` as
   `NEYNAR_API_KEY=`. Then make the signer ownwire casts with, once:

   ```bash
   uv run autonomedia-ideas farcaster-signer --app-fid <your fid>
   ```

   It shows the account it will sign as, then asks for that account's
   recovery phrase in a hidden prompt. The phrase signs one key request in
   memory and is never stored, logged or sent; a phrase that is not the fid's
   custody key is refused before anything is sent. Open the link it prints in
   the Farcaster app on your phone and approve; it then prints
   `NEYNAR_SIGNER_UUID=…` for `.env`. Neynar sponsors the onchain fee and
   charges credits (the free plan has 10M a month; a cast costs 150). If you
   would rather not type your main account's phrase, sign with a separate app
   account's fid and phrase: you still approve the key from your main account.
   `--status` shows the current signer. Casts hold 320 bytes, not characters.
5. **Nostr (always signed and sent to relays; there is no browser path and
   no company):** put your account's secret key in `.env` as
   `NOSTR_SECRET_KEY=` (`nsec1…` from your Nostr client's key export, or hex).
   That key *is* your Nostr identity: whoever holds it can post as you, and it
   cannot be rotated, so keep it only in `.env`. ownwire never stores, logs or
   shows it. Optionally list relays in `NOSTR_RELAYS=` (comma-separated
   `wss://` URLs; the default is relay.damus.io, nos.lol and relay.primal.net).
   A note is published when at least one relay confirms it; the link opens on
   njump.me. **Check** reads your profile name from the relays. If you would
   rather not use your main key, make a separate Nostr account for ownwire.
**Connect without pasting keys (dashboard or CLI).** On the Platforms page,
Lens, Farcaster (and Mastodon once it posts through its API) have a **Connect**
button. It opens a dialog that asks only for a wallet address, an fid or your
server's name:

- **Lens:** sign Lens's sign-in message in your browser wallet (or anywhere,
  and paste the signature). The sign button appears only in a browser that has
  the wallet extension, so open the dashboard there; without one the dialog
  shows how to sign with a phone wallet. If the wallet has several Lens accounts, pick one
  from the list (CLI: `-p account=@name`).
- **Farcaster:** sign the signer request in the wallet that holds your
  account's custody address, then scan the QR code with your phone and approve
  in the Farcaster app. `NEYNAR_API_KEY` must be in `.env` first.
- **Mastodon:** enter your handle (`@you@mastodon.social`), profile address or
  server, open the authorize page, approve ownwire, paste the code.
- **Threads:** the dialog lists the steps to make your Meta app and find these
  values. With `THREADS_APP_ID`, `THREADS_APP_SECRET` (and
  `THREADS_REDIRECT_URI`, the https address registered in your Meta app) in
  `.env`, allow ownwire on Meta's page, then paste the code (or the whole
  address) it redirects to. ownwire keeps the 60-day token fresh.
- **Bluesky:** enter your handle, approve ownwire on Bluesky's own page; it
  sends you back to your ownwire app (`http://127.0.0.1:8000`), which
  finishes by itself; the dialog notices and shows the account, with no code
  to paste. No app password is needed; if `BLUESKY_HANDLE` and
  `BLUESKY_APP_PASSWORD` are in `.env`, they still win.
- **Nostr:** keep your key in a signer app (nsec.app, Amber, nsecBunker):
  paste its `bunker://` address and approve, or show the QR code and scan it
  with the app. ownwire then asks the app to sign every post, so the app
  must be reachable (or set to approve ownwire automatically) when the
  scheduler posts. `NOSTR_SECRET_KEY` in `.env` still wins.

The same steps run from the CLI as the operator: `uv run autonomedia-ideas do
connect.start -p platform=mastodon -p method=oauth -p instance=mastodon.social`,
then `do connect.finish -p flow_id=<id> -p code=<code>`. Stored credentials go
to `runtime/api_tokens/<platform>.json` (readable by you only); a value in
`.env` still wins. `do connect.status` shows what each platform is missing.

**Removing a platform** (Platforms page, Remove) wipes its browser profile and
recorded account *and* deletes the API credentials Connect stored for it
(`do connect.forget -p platform=<name>` does only the latter). It does not
touch `.env`: if a token there still connects the platform, the answer says
so, and the scheduler keeps posting through the API until you remove it
from `.env` (or take the platform out of `publishable_platforms`). Platform
side, revoke the app there too if you want the token dead everywhere
(Mastodon: Preferences, Account, Authorized apps; Threads: Meta's app
settings; Farcaster: the signer in the Farcaster app).

6. **Lens (always the Lens API; there is no browser path):** first turn on
   *signless* for your account in your Lens app (on Hey: settings, signless
   transactions). Signless lets the Lens API sign and send your posts, so
   ownwire never needs your wallet after sign-in. **Signless is not enough:**
   the Lens app you sign in through must also pay the network fee
   (sponsorship). Lens's public app, the default, sponsored nothing on
   2026-12-22, so posting needs `LENS_APP_ADDRESS` set to an app that sponsors
   your account; Connect and Check say when it does not. Sign in once:

   ```bash
   uv run autonomedia-ideas lens-login --external
   ```

   It asks only for your wallet address, finds the Lens account it owns or
   manages, and prints Lens's sign-in message. Sign that message in your own
   wallet ("Sign message"; it cannot move funds or approve anything) and paste
   the signature back. ownwire checks the signature comes from that address
   before sending it, and you type no secret here. Sign within a few minutes:
   Lens's message expires.

   Safer still, keep your main wallet out of it entirely: in your Lens app,
   add a fresh, empty wallet as an *account manager* (with token transfers
   off), and sign in with that wallet. If it ever leaks, remove it in the Lens
   app; your funds and other accounts are not exposed.

   Without `--external`, `lens-login` asks for the recovery phrase (or private
   key) in a hidden prompt and signs the message itself; the secret is used
   once in memory and never stored, logged or sent. Never type the phrase of a
   wallet that holds funds. What is kept is the session, in
   `runtime/api_tokens/lens.json` (readable by you only). It renews itself
   while ownwire runs. If ownwire was off for over a week, run `lens-login`
   again. `--account @name` picks one of several accounts; `--status` shows
   the session and whether it can post. A post that would need a wallet
   signature (signless off, or not sponsored) is refused before anything is
   sent. Links open on hey.xyz. Optionally set `LENS_APP_ADDRESS=` to your own
   Lens app (default: Lens's public app), then sign in again.
7. **Buffer (X, LinkedIn, Facebook Page):** connect each network in
   Buffer (publish.buffer.com; the free plan allows 3 channels, so don't spend
   one on Mastodon or Bluesky, which post directly). Then Settings → API →
   create a key and put it in `.env` as `BUFFER_API_KEY=`. If Buffer holds two
   channels of one network, name the one to use:
   `BUFFER_CHANNELS=x=<channel id>`; the Check button lists the ids.
8. Restart the app (it reads `.env` at start).
9. Setup → Platforms → **Posts through** on its card: choose *Official API* or
   *Buffer*.
10. Platforms → **Check** on its card: it calls the API and should come back
    green with your handle. The card now says "posts through the official API"
    (or "posts through Buffer").

Through Buffer, a post is sent at once (*share now*): ownwire's scheduler
still decides when, and Buffer's queue (10 scheduled posts per channel on the
free plan) never fills. ownwire waits up to about 45 s for Buffer to report
the post sent and records the post's own link. If Buffer reports an error
(for example X refusing a duplicate), nothing was posted. If it is still
sending after the wait, the result is *needs review*: look at Buffer's Sent
tab before retrying. The free plan allows 600 API requests a day; one post
uses about five.

Publishing then works as before (approve → Publish now or the scheduler); the
proof link comes from the API's answer and the post is read back. A refusal
(too long, rate limited) posts nothing and can be retried; a lost answer after
sending is *needs review*: open your profile to see whether it posted, as with
the browser. To go back to the browser, untick the platform.

## Engagement and the Inbox

Every platform with API credentials in `.env` has its numbers and replies
read in the background, whether it publishes through the API or the browser:
reading is harmless. Every `engagement_interval_minutes` (*Check replies and
numbers every* in Settings, default 120; 0 stops it) the worker reads:

- **numbers** — likes, reposts, replies, quotes and views of posts published
  within `engagement_window_days` (default 14), shown under
  *Calendar → Results*;
- **the inbox** — replies, mentions and quotes, shown on the **Inbox** page
  with the number of new ones in the menu. A platform's first read stores what it
  finds as already read (you saw that backlog on the platform).

In the Inbox:

- Click a line to read it. That marks it read; *Mark as new* takes it back.
  *Answer on …* opens it on its platform: ownwire never replies, likes or
  posts from here.
- **Replies to my posts** (quotes too), **Mentions** and **Everything** say how
  many are new. *Mark all read* covers what is shown, and can be undone.
- Unread items older than 14 days stay in the list but no longer count as new.
- **Not interested** hides that sender on that platform, now and later. Nothing
  happens on the platform. *Hidden senders*, below the list, brings them back
  with everything they wrote.

**Check now** on either page reads at once (the worker runs under
`just start`). *Last read* below the Inbox shows when each platform was read and
why a read was incomplete. A failed read never changes a session or halts
publishing.

| Platform | Numbers | Inbox | Needs |
|---|---|---|---|
| Mastodon | likes, boosts, replies, quotes | mentions, replies, quotes | token scopes `read:statuses read:notifications` |
| Bluesky | likes, reposts, replies, quotes | replies, mentions, quotes | the app password |
| Threads | views, likes, replies, reposts, quotes | direct replies to recent posts | `threads_manage_insights`, `threads_read_replies` |
| Farcaster | likes, recasts, replies | mentions, replies, quotes | `NEYNAR_API_KEY`, the approved signer |
| Nostr | reactions, reposts, replies, quotes (as the relays hold them) | notes that tag you | `NOSTR_SECRET_KEY` |
| Lens | upvotes, reposts, comments, quotes | comments, mentions, quotes | `lens-login` |
| X, LinkedIn, Facebook Page | as Buffer reports them | comments and mentions | `BUFFER_API_KEY` |

Buffer's engagement inbox is marked experimental in its API and may not cover
every network or plan; when it refuses, the reason shows under *Last read*
in the Inbox. Each Buffer read uses about five of the free plan's 600 daily requests
per channel. Posts published before schema v10 are matched by their link on
Mastodon and Bluesky only.

## Hot topics (Phase 7)

Research runs only when you click **Research now** on the Topics page (or run
`just research`). It reads public feeds, groups what it found into topics, and
keeps every run; nothing is drafted, approved or posted.

- **What it reads.** Settings → Advanced → Research: the sources, watch terms (searched on
  Google News together with every brand in the ledger), subreddits, region and
  language, the Mastodon instance. Reads are plain GETs with no sign-in;
  responses are cached for 30 minutes in `runtime/research_cache/`, so a second
  click soon after costs the feeds nothing.
- **A run ends** `done`, `partial` (a source failed; the Topics page names it,
  and a `research.source_failed` warning shows under Problems), or `failed`
  (every source failed). Reddit refuses unknown clients from time to time
  (404/429); Bluesky's trending endpoint is unofficial. Either failing only
  makes the run partial.
- **Topics.** With model rewrites on, the model groups items into at most 12
  topics with 2-3 sentences of context and tags. Every topic must cite the items
  it came from; one citing something that was not fetched is dropped (the run
  shows how many). With the model off or failing (one retry, then fall back),
  items sharing headline words become topics with no context; the run says
  "grouped by shared words". Red chips are ledger brands found in the topic's
  sources, matched in code; related ideas are ideas that name those brands.
- **Use topic** opens New idea prefilled: the title, "Your take:" for your
  comment, the context and the lead source link. Pick platforms and create; the
  idea is one-shot and remembers its topic (the card then says "used in 1
  idea"). From there it is the normal draft → check → approve path. Google News
  links are Google redirect links; replace one with the article's own address
  before you post it.
- **Without the app running** (`just start`), the click only queues the run;
  the Topics page says the background worker is not running. `just research`
  runs one in the terminal instead.

## Alerts (P5.5)

The alert rules say what is wrong *right now*; *Needs you* is made from them. Each
line disappears by itself once you fix the cause; clicking a line opens the
page that fixes it. Errors come first.

| Rule | Level | Fires when | Fix it on |
|---|---|---|---|
| `halted` | error | publishing, or one platform, is halted | Scheduler (clear halt) |
| `session_expired` | error | a publishing platform is signed out or never connected | Platforms (reconnect) |
| `scheduler_stale` | error | the scheduler loop has not beaten for over two ticks + 3 min | restart the app |
| `backup_failed` | error | the newest backup attempt failed and none succeeded since | Settings; check disk space |
| `safe_mode` | warning | `AUTONOMEDIA_SAFE_MODE` is set, so nothing publishes | unset it and restart |
| `recurring_overdue` | warning | recurring ideas are past their maximum gap (one line per platform) | Results |
| `recurring_due_unready` | warning | a recurring idea is due within 3 days with no approved fresh variant | Review (approve one) |
| `runway_low` | warning | under 7 days of fresh approved posts at the real pace | All drafts / Review |

Only platforms that publish and are not paused are watched. Before go-live,
expect `runway_low` on platforms without approved texts, and `recurring_overdue` (*N never posted*)
for drafts approved longer ago than their longest gap. On Today these three are
one card: the ideas to review. Warning and error events of the last day are a
card of their own (*problems in 24 hours*); those are history.

```bash
uv run autonomedia-ideas alerts            # exits 1 when any alert is an error
uv run autonomedia-ideas alerts --json
uv run autonomedia-ideas alerts --rules    # the registry
```

## Reviewing drafts (P4.3, M36)

The **Review** page shows one idea at a time. An idea has at most two texts:
a short one for the micro-blogs and a long one for LinkedIn and Facebook. Each
text is one card, short above and long below, in the same place for every idea.
The text is on the left; when the platform posted the idea before, the old text is
on the left and the new one on the right. The card's icons show the exact post for each platform, with that
platform's handle, tags and link. Ideas with a failed check come first, then the ones due
soonest. Passing drafts start as *Will be approved*: drop what is wrong and
press `Enter`.

| Key | Does |
|---|---|
| `Enter` | take the step: approve, drop, and open the next idea |
| `1`–`9` | drop that text, or keep it after all |
| `k` | keep the text that went out last instead of the new one |
| `j` | next text |
| `e` | edit the focused text in place, for all its platforms (`Ctrl`/`Cmd`+`Enter` saves) |
| `r` | new version: say what should change, or leave it empty for other wording |
| `←` / `→` | previous / next idea, deciding nothing |
| `z` | undo the last step, edit or new version |

- A draft with a failed check, or an image without alt text, says *Needs a
  look*. `Enter` leaves it, unless you press **Approve anyway** on it.
- **Only <platform>** edits or drops one platform's post; edited, it gets its
  own card.
- **Write shared texts** appears on ideas whose platforms still have separate
  drafts. At most two new texts take their place; undo brings them back.
- *The text looks cut off* means that it stops in mid-sentence: at three dots, a
  comma or a word like "the". If you want it like that, press **Approve anyway**.
- *Nearly the same as an earlier text* means a post that went out, or another
  text that waits.
- A dropped draft is kept and never posted. No other one is written by itself,
  unless you turned the reserve on.
- Undo works until a draft starts posting. It covers the steps since you
  opened the dashboard; after a reload, approve or edit a draft in All drafts.
- The line above each card says where every platform of the idea stands: to review
  here, approved, posted, dropped, no text yet, turned off, or not used by this
  idea. Only *To review here* needs you. **Write** or **Add** gives a platform its
  first text; **Open the idea** has the rest.
- Older versions, the last post and the passed checks are under *Details*.

Nothing on this page publishes; an approved draft only becomes eligible for
the scheduler. The commands below work on the full list of drafts.

```bash
uv run autonomedia-ideas review               # what is waiting, with check results
uv run autonomedia-ideas reject <content_id>
uv run autonomedia-ideas approve-passing <idea_id>
```

### When an idea returns (M36S3)

Four days before a recurring idea returns, ownwire writes one refreshed text
and leaves it in Review: the text that went out on the left, the new one on the
right, changed words underlined. Platforms that return within the idea's
interval (at least two weeks) share it.

- `Enter` takes the new text, `e` edits it, `k` keeps the old one.
- An unread refresh never posts, and no bulk or automatic approval takes it.
  Until you decide, the idea does not return and other posts take the slot.
- An old text goes out again no sooner than 60 days after its last post, and
  never on X. It cannot be kept when it breaks a rule of today, for example when
  its category's `#ad` rule changed since.
- If you drop a refresh, no other is written for that return. Use *Generate
  drafts* on the idea, or write one yourself.
- It needs AI writing. *Refresh before a return* in Settings sets the
  days; 0 turns it off.

```bash
uv run autonomedia-ideas do refresh.status    # what is due, what is queued
```

## Campaigns (M38)

Ideas on one topic can be one **campaign**. Its texts then take turns:

- **On one platform** they alternate. Two texts that each repeat every 28 days
  post 14 days apart, and none posts twice while the other has an approved text
  waiting.
- **Across platforms** a topic covers its whole interval: every 4 weeks on nine
  platforms is a post about every third day, not nine days in a row. This holds
  for every recurring idea, also one without a campaign; but two ideas on one
  topic count apart until you join them.
- **Across ideas** the days are shared: a day takes as many recurring posts as
  your ideas need on average, and one more when the last week fell behind (a
  closed computer, say).
- **A new idea** is on all its platforms within about four weeks, also when it repeats
  more slowly. Until its longest gap has passed since the approval, it is not overdue.
- **A one-shot idea** goes out over a week. For news, choose *Once, right away*
  under *Repeats*: then only the usual gaps between posts hold it back.
- **The interval you choose stays**, as long as a platform's ideas ask for no more
  than 85% of its daily limit. On a fuller platform it grows, as before.
- A text close to its longest gap goes anyway, and a set time and **Publish now**
  ignore all of this.

**Library → Ideas** lists topics that several ideas share. **Join** makes them a
campaign, **Not now** hides the offer; both can be undone. An idea leaves again
with **Leave campaign** on its page. Drafts, approvals and history never
change. ownwire only offers, it never joins by itself.

```bash
uv run autonomedia-ideas do campaigns.list
uv run autonomedia-ideas do campaigns.join -p 'idea_ids=["006","015"]'
```

## A new idea (M39)

Press `n` on any page, paste a text, press `Enter`. ownwire reads it in code, no
model, and shows on one line what it found:

- a **link** and **#tags** go to their own fields. They leave the text when they
  stand apart from it, not when they are part of a sentence;
- a **brand's handle** becomes its token. A handle no brand has is pointed out and
  goes out as typed;
- with the **same link** as an earlier idea, it takes that idea's topic and
  category. An unknown link with a referral code goes to the category with
  `#ad`, or to *Referral links* when none has it;
- **Add to campaign …** is offered when it fits, and is off until you tick it.

Press any part of the line, or **More…**, for the full form with everything filled
in, and to attach an image. `Shift Enter` makes a new line in the box.

The drafts are written in the background and wait under *Needs you* for review;
nothing is approved. If writing fails three times, *Needs you* says so: open the
idea and press **Generate drafts**. Undo (`z`) archives the new idea.

### Not an idea yet: a note (M41)

**Library → Notes** keeps a thought exactly as you type it (`Ctrl/Cmd Enter` saves).
In *New idea*, **Keep as note** does the same with what you have written so far.

- **Make an idea** puts the note in the *New idea* box; add it as usual. The idea's
  page shows your original words under *From your note*.
- A used note cannot be changed. Undo or archive an idea that was never posted, and
  its note is open again.
- **Drop** puts a note away and can be undone. Under *Dropped* you can delete it for
  good; database backups keep it until they expire.
- When the text is Turkish, *New idea* asks whether to **write the posts in** Turkish or
  English. Read an English one with care: some free models translate badly.
- Review shows your words beside the draft. Numbers, links and brands you did not say are
  underlined, and the draft **needs a look**: edit it, ask for a new version, or press
  *Approve anyway*. A claim made up without any of these is not found, so read it.
- **Search** needs every word you type, in the note, its author or its tags. Case and accents do not matter.
- **Tags:** type them under a new note, or press **Add tags** on one, separated by commas; the tags in use are offered below (at most 10, 30 characters each). Press a tag to see only its
  notes, and again to see all. A tag is gone when its last note loses it.
- Notes are private: no model, agent or Chat reads them. The idea made from one is
  like any other: AI writing gets its text, and agents may read it.

```bash
uv run autonomedia-ideas do notes.add -p 'text=A client asked why vesting takes so long'
uv run autonomedia-ideas do notes.list -p q=vesting
```

### From your phone: Telegram (M45)

What you send or forward to your own bot becomes a note. Nothing sent there is ever posted.

**Set it up once**
1. In Telegram, open **@BotFather**, send `/newbot`, and choose a name and an address name.
2. It answers with a token. Whoever has it can read what you send to the bot: put it straight where
   ownwire keeps its secrets, as `TELEGRAM_BOT_TOKEN` (on a server: the environment variables of the
   app; else `.env`), and restart ownwire.
3. **Library → Notes → Connect Telegram → Open Telegram**, then press **Start**. The link works once, for
   10 minutes.

**Whose words**

| You send | Kept as |
|---|---|
| a thought, or your own forwarded message | your words |
| something forwarded from others | theirs, with the name; add your view, then it can become an idea |
| a text of 500 characters or more | the bot asks: *Mine* or *Someone else's* |

- When the bot asks what you think, **just write**: your next message within 10 minutes joins that
  note. *Keep it separate* undoes that.
- **Reply** to an earlier message (swipe it) to add to its note. **Edit** a message to correct it.
- Forwarded together and written within five minutes by one person: one note. Links stay apart.
- Pictures, sound and files are not kept yet, only their captions.
- *Make an idea* on your view of someone's text brings the first link of that text along. Take it out if
  you do not want it.
- **The daily question** comes to the chat too. Reply to it, or write right after it. *Later* asks again tomorrow. `/call` after a meeting asks
  what it taught you.
- **Alerts** tell you once when something needs you.
- **Approve texts:** first switch on two-step verification in Telegram itself (*Settings > Privacy and Security*), because whoever can use your
  Telegram can then approve posts. Then turn on *Approve texts in Telegram* in ownwire's *Settings*. One text comes at a time, between 8
  and 22 o'clock; `/review` asks for the next one now. *Undo* works until it is posted. What needs a closer look stays in Review.
- Each of the three has its switch in *Settings*, under *Telegram*.
- **Telegram can read bot chats.** Send no passwords, keys or clients' secrets.
- Only one ownwire may read a bot. "Another program reads this bot's messages" means a second one runs
  with the same token.
- Telegram keeps messages for 24 hours while ownwire is off. After 6 hours without an answer, Today says so.
- Lost the phone, or the token? Send `/revoke` to @BotFather and press **Disconnect** on the Notes page.

### A question a day (M41)

From 17:00, Today may show **A question for you**. It asks what is behind a note you
wrote 1 to 7 days ago, what changed in a campaign that got no new idea for 30 days, or
your view on something.

- **Keep answer** (`Ctrl/Cmd Enter`) saves your words as a private note; **Make an
  idea** then takes it on. An answer about a campaign offers to join it.
- **Later** brings the question back at the next 17:00. **Skip** closes it. Undo takes
  back any of the three.
- There is one question a day at most, and none is made up for a missed day. Three
  skips in a row make it one a week until you answer one. Unanswered, it goes away
  after 3 days.
- A short answer gets **one more** question, such as "Can you give an example?". Its
  answer is added to the same note. **That is all** goes on without it.
- Posts come first: one of the last 7 days that someone answered at length, or that got
  at least 5 reactions and 3 times the platform's usual number.
- ownwire picks the question by fixed rules; no model writes or reads it.
- **Setup → Settings → Advanced → Questions**: switch it off, change the hour or the
  language (`en`, `tr`), or write your own questions, one per line. Yours replace
  ownwire's list.

## Articles (M43)

**Library → Articles** is where a text for your website is written. Nothing leaves this
computer until you approve an article and press **Publish**.

- **Start** with a title, with **Import a file** (Markdown), or with **Make an article** on a
  note. The note's words are copied as they are, and the note then counts as used.
- **Write** on the left; the preview is on the right. Save with the button or ⌘S. Unsaved text
  stays while you move through ownwire, but not when you close the page: the browser asks first.
- **Your own editor:** press **Export**, change the file, then **Read a file**. That becomes the
  next version. The address name stays, whatever the file is called.
- **Versions** keeps every saved text. **Open in the editor** brings an old one back; it counts
  again once you save it.
- "Version 4 was saved since you opened version 3" means an agent or another window saved
  meanwhile. Nothing was written over: copy what you need, then **Discard changes**.
- **Agents may read and edit this article** is off unless an agent started it. An agent can
  never see your other articles. Chat and ownwire's own model see none.
- **Before it is published** checks the saved text. *Needed* must be fixed first: a missing
  description, a name your site already uses, a picture without a description. *Look* is for your
  eyes only, and never stops you. If it says your site's list was not read, open **Site posts**.
- **Approve** is for the version you see. Any change after it, also by an agent, needs a new one.
- **Rehearse** shows the file as it would be published today. It stays on this computer, in
  `runtime/rehearsals/`.
- **Archive** puts an article away; only an archived one can be deleted for good.

Import reads titles, lists and quoted text in the file's header. It names the fields it does not
keep, such as `date`, and says which line it cannot read.

### Publish an article (M43S3)

**Once, before the first one:**

1. On GitHub: your picture → **Settings** → **Developer settings** → **Personal access tokens** →
   **Fine-grained tokens** → **Generate new token**.
2. Give it a name and an **Expiration** (90 days is a good length). Under **Repository access**
   choose **Only select repositories** and pick your website's repository, nothing else.
3. Under **Permissions**, for the repository: **Contents** read and write, **Pull requests** read
   and write, **Actions** read-only. **Generate token**.
4. Put it into ownwire's `.env` yourself as `SITE_GITHUB_TOKEN=…` and restart ownwire. Treat it
   like a password to your site; never paste it into a chat.
5. **Setup → Settings → Advanced → General → Your website's repository**: `owner/name`.

The repository needs a workflow `.github/workflows/check.yml` that runs on pull requests.

**Then:** approve the article, press **Publish**, confirm. It takes a few minutes, and you can leave
the page. GitHub keeps the text for good, also when you take the page back.

| It says | What to do |
|---|---|
| waiting for your site's check | nothing; it is merged when the check passes |
| your site's check did not pass | nothing went live. Open the link, correct the article, approve it again |
| GitHub refused the token | the token expired or lacks a permission: make a new one, restart, **Look again** |
| the page answers 404 for too long | your site did not build. Look at your hosting, then **Look again** |
| the pull request was changed on GitHub | look at it there; **Stop** closes it |

**Take back** opens a pull request that removes the page. Merge it on GitHub yourself.

## Two copies of ownwire (M44)

Only one copy may post. Beside the mode, the left panel shows the name of the machine, such as
*SERVER*, or *MOVED*.

- **"Live was switched on at another machine":** this database came from there. Here it rehearses until
  you go live yourself. Before that, make sure the other copy is stopped.
- **MOVED:** `move-out` handed this copy over. It posts nothing. To use it again after all: stop the other
  copy, then `uv run autonomedia-ideas move-out --undo`.
- Setting up a server: `docs/deployment_guide.md`.

## Your website's posts (M42)

**Library → Site posts** lists what is on your website, posts you never shared first.
Set the address once under *Setup → Settings → Advanced → General → Your website*. The site
must offer its list at `/blog.json` (version 1).

- It opens on English posts that can be shared. Change *Language*, *Section* and *Show*, or
  search in titles, texts and tags.
- **Shared as …** opens the idea that has the post's link. **Not for sharing** is what the
  site says about it.
- ownwire reads the list once a day, and when you press **Refresh**. When a read fails, the
  posts stay as they were and the page says why; it tries again after 6 hours.
- A list that lacks more than half of the known posts is taken for a mistake. If you did
  remove them, press **Use the new list**.
- The list alone is read each day; a post's text only when you open **Share**.

**Share** offers three texts of the post, each of which becomes an idea of its own:

- **The description**, ticked at first.
- **A passage**: choose a paragraph. You may shorten it, but the words stay as in the post.
  Quotes, lists and code are not offered.
- **A question it answers**: one found in the post, or your own.

The ideas are one-shots for the platforms of *Own work*; change them in the dialog. The
drafts wait in *Review*, where what the model added is underlined. **Share again** adds
another text to the same campaign. Two texts of one post go out on a platform at least 72
hours apart (*Same-link window*). A post you take off the site holds its drafts: "the linked
post is no longer on your site".

```bash
uv run autonomedia-ideas do posts.refresh
uv run autonomedia-ideas do posts.list -p lang=en -p q=games
uv run autonomedia-ideas do posts.share -p name=my-post -p 'question=Why does it matter?'
```

## The Library (M38)

**Library → Ideas** has one row per campaign; an idea on its own is a campaign
of one. A row shows category and rhythm, the platforms, the next post within 7
days, the last one, and what it waits for. Paused ones come last.

- **Platform marks** speak for all texts of the row. Pressing one adds the
  platform everywhere, or removes it everywhere and withdraws its approvals.
- **Open** a row for its page: *Text* (edit, pause, image), *Drafts*,
  *Schedule* (when it posts, or why it waits) and *Results* (every attempt with
  its link). `Esc` or the browser's Back returns to the list.
- **Change several:** tick rows, then *Change…* (category, how often, platforms),
  *Pause*, *Resume* or *Archive*. Only rows you see are changed.
- To give ideas with a rhythm of their own back to their category, choose
  *Repeats: As the category*.

Every change offers Undo, also for approvals that a removed platform took away.
Drafts keep their words. When a new category turns `#ad` on or off, the page
names the drafts still written under the old rule.

```bash
uv run autonomedia-ideas do ideas.change -p 'idea_ids=["006","015"]' -p follow_category=true
```

## Archiving an idea (P3.3)

Nothing deletes an idea. **Archive idea** on the idea's page (or
`uv run autonomedia-ideas archive <idea_id>`) hides it from the Ideas list, the
queue and the recurring Overdue count, and every draft of it reads *archived*.
Its drafts and posting history are kept. It does not ask; the note offers Undo.
Later, choose *Archived* in the Ideas filter
and press **Unarchive idea** (or `archive <idea_id> --undo`) to bring it back
with its approvals.

## Brand handles and re-render (M24)

The Brand Ledger is the only source of `@handles`. Add a brand and give it one
handle per platform; the same idea can then mention the right account on each
network:

```bash
curl -s -X POST http://localhost:8000/api/brands \
  -H 'content-type: application/json' \
  -d '{"key": "openai", "display_name": "OpenAI", "hashtag": "#OpenAI"}'
curl -s -X PATCH http://localhost:8000/api/brands/openai \
  -H 'content-type: application/json' \
  -d '{"hashtag": "#OpenAIResearch"}'
curl -s -X PUT http://localhost:8000/api/brands/openai/handles/x \
  -H 'content-type: application/json' \
  -d '{"username": "@OpenAI", "profile_url": "https://x.com/OpenAI"}'
```

Write `{{brand:openai}}` in the idea body. Generation resolves it per platform
before the model or template runs. A known brand with no handle for that
platform gets its baseline hashtag (`#OpenAI` by default, editable in the Brands
view) instead of an unofficial account. An unknown brand is not fatal to
drafting: it leaves `⟨unresolved:openai⟩` in the text, shows a warning in the
All drafts matrix, and makes the publish gate return `409` with the platform and
token. Fix the ledger, then **Re-render** that idea/platform; re-rendering
appends a new unapproved spec row and leaves the old specs untouched. Adding the
handle also replaces the hashtag with that account on the next render. Approve
the new row before publishing.

`profile_url` is shown to the operator only and is never sent to the model or
fetched. Freshness is manual: **Recheck** stamps the row again, and
`BRAND_STALE_DAYS` (default 90) only drives the warning. **Archive** hides a
brand from the picker and coverage warnings without deleting its rows; unarchive
restores it. Archived brands still resolve in existing stored drafts, which is
why old content keeps rendering.

## How often an idea posts: categories and frequency (M35)

Every idea belongs to a **category** (*Own work*, *Referral links*,
*One-shots*, or one you add under **Setup → Categories**). The category says
how often its ideas post, which platforms and hashtags a new idea starts with,
and whether its posts carry `#ad`. Untick *Posts carry #ad* and save, and the label
also leaves that category's drafts; approved ones stay approved. *Referral links*
then say it in words ("My referral link is below."); a draft that got these words
waits for review again.

- **New idea** and **Edit idea** have one row for it: *Category* and *Repeats*.
  *As the category* follows it: change the category later and the idea changes
  too. Any other choice (once over a week, once right away, weekly, every 2, 4 or 8 weeks, other) is the
  idea's own and stays.
- A line below warns when a platform is asked for more regular posts a week
  than its daily limit allows. **Setup → Categories** shows the whole table
  and, when it does not fit, proposes slower frequencies; *Use this* saves them.
- Changing a frequency never touches drafts, approvals or history. Changing
  the link, hashtags, text or `#ad` rule in Edit offers a redraft.

The older route still works and makes the frequency the idea's own:

```bash
curl -s -X POST http://localhost:8000/api/ideas/{id}/policy \
  -H 'content-type: application/json' \
  -d '{"cooldown_hours": 72, "lifetime_days": 30}'
```

`cooldown_hours` defaults to `168` and is a floor per idea and platform (a
fresh rewrite counts from its spent predecessor's post): a full platform or the pool
stretch can multiply it up to `SCHED_MAX_INTERVAL_DAYS`. `0` posts on the next tick and is distinct
from an absent value — only a cleared field falls back to the weekly default.
Empty `lifetime_days` means evergreen; a number retires the idea that many days
after its **first published** post, not from creation. A retired row stays
visible with the reason `lifetime reached` and re-enters selection if the
operator clears the window. A policy edit leaves stored drafts, approvals and
`post_history` untouched.

## Idea kinds: one-shot and recurring (P3.1)

A **recurring** idea must be seen on every platform it targets at least once
per its longest gap: 30 days (setting *Recurring ideas: longest gap*) unless the
idea sets its own. A **one-shot** idea promises nothing. RefLink and
SelfPromotion ideas start recurring; any idea can be switched either way.

```bash
uv run autonomedia-ideas kind <idea_id>                        # show
uv run autonomedia-ideas kind <idea_id> recurring --max-gap 14 # its own gap
uv run autonomedia-ideas kind <idea_id> recurring --default-gap
uv run autonomedia-ideas kind <idea_id> one_shot
```

The dashboard sets this with *Repeats* in Edit idea (both *Once* choices are one-shot).
Results (Details) and the overdue alert measure recurring ideas against their own
gap. The scheduler takes overdue ones first.

## Backups and restore

```bash
just backup                 # list, newest first
just backup create          # take one now
just backup restore runtime/backups/autonomedia-<time>-<reason>.db
```

Restore refuses while the app or a scheduler runs (stop it, or
`launchctl bootout gui/$UID/com.autonomedia.runtime` when started at login). It
verifies the file, saves the current database as a `pre-restore` backup, swaps the
file in, then migrates it forward if it is older. Drill run 2026-12-16 on a copy of
the live database: v0 → v1 with a verified pre-migration backup, row counts
unchanged, then a full delete restored to identical counts.

If `/api/health` shows `db: failed`, stop the app and restore the newest backup.

## Queue and halt commands

```bash
uv run autonomedia-ideas schedule            # human-readable queue
uv run autonomedia-ideas schedule --json     # full view + selected row
uv run autonomedia-ideas pause <content-id>  # or --idea/--platform
uv run autonomedia-ideas resume <content-id>
uv run autonomedia-ideas halt "why"          # stop everything
uv run autonomedia-ideas halt --platform x "why"   # stop one platform
uv run autonomedia-ideas clear-halt          # clear the global halt
uv run autonomedia-ideas clear-halt --platform x
```

Automatic halts are per platform (decision D6): a sign-out, an ambiguous
outcome, an interrupted attempt or three failures in a day stop only the
platform involved. They show in the **Halted platforms** banner (every page),
the Live block and the Scheduler page, each with its own Clear button.

The dashboard is a fixed rail plus view tabs. The rail shows version, halt
state, `db`/`runtime`/`tests`/`src` indicators (`ok`, `missing`, `unknown`), and
every platform's connection status. Ideas filters by text, status, platform and
category while you type; All drafts has one row per idea with
its texts inside, filtered by search, platform and status; Brands edits identity, per-platform handles,
freshness and archive state.

Health JSON (`GET /api/health`) is
`{version, increment, db, runtime, tests, src}`. A failing section reports
`unknown`; the endpoint never returns 500.

Profile resolution (same for `just connect`, compose or publish):

| Setting | Default | Override |
|---|---|---|
| Database | `runtime/autonomedia.db` | `AUTONOMEDIA_DB_PATH` |
| Profile root | `runtime/browser_profiles` | `BROWSER_DATA_DIR` |
| Platform profile | `<root>/<platform>` | `<PLATFORM>_BROWSER_DATA_DIR` |
| Platform URL | platform default | `MASTODON_URL`, `LINKEDIN_URL`, `X_URL` |
| Draft renderer | `on` (LLM) | `AUTONOMEDIA_LLM=off` |
| Brand freshness warning | `90` days | `BRAND_STALE_DAYS` |
| Publish kill switch | `false` (off) | `PUBLISH_ENABLED=true` |
| Publish platforms | `mastodon` | `PUBLISH_PLATFORMS=mastodon,x` |
| Minimum publish spacing | `30` seconds | `PUBLISH_MIN_INTERVAL_SECONDS` |
| Scheduler mode | `off` | `SCHEDULER_MODE=dry` or `live` |

There are no API tokens. Session state lives only inside the persistent browser
profile; the runtime never reads or logs cookies.

# DEVELOPMENT RULES

1. Build smallest working version first.
2. Prefer inspectability over cleverness.
3. Avoid abstraction until repeated pain appears.
4. Keep AI layer thin and strictly moderated.
5. Preserve platform isolation.
6. Always capture failures (Screenshots, Logs).
7. Prefer boring reliability.

---

# UX/UI RULES

1. **Extract Domains:** Do not cram all operations into a monolithic table or an infinite scrolling screen.
2. **Command Center is an Inbox:** The root view should only contain items that require human operator action (approvals, failed jobs, quick triage).
3. **One-Click Resolutions:** Design flows so that fixing a failure or approving a post takes exactly one click from the operational view.
4. **AI is a Workflow:** Do not treat AI review as a single HTML box. It requires diffs, traces, and platform-specific checks. Build it as a first-class subsystem.

---

# PLATFORM COVERAGE

All six connectable platforms have composer handlers and a per-platform
permalink verifier: Mastodon, LinkedIn, X, Threads, Bluesky and Facebook Pages.
Draft generation targets the platforms declared on an idea; publish stays
limited to `PUBLISH_PLATFORMS`, which defaults to Mastodon. Enable a platform
only after one supervised real post proves its composer, click target and
permalink. Do not add a platform by copying a handler without that evidence.


# COMMON FAILURE MODES

## Idea & Content Verification Requirements

-   **E2E Testing Mandate:** Every UI feature related to `Idea` management and its content rendering (e.g., scheduled posts, AI-generated variants) must have corresponding e2e tests before merge. This includes explicit test coverage for `Idea`-specific statuses (e.g., Pending AI Rewrite, Ready to Post, Published).
-   **Command Center Visibility:** The Command Center (operational view) must expose "Unqueue" or "Retry" actions for any `Idea`-related queued item (e.g., failed AI rewrites, stalled posts) to match operational expectations.
-   **Badge Coverage Completeness:** Test assertions for dashboard badges displaying `Idea` or post status must validate:
    +- All expected statuses display (no silent omission).
    +- Verified/unverified status renders correctly for each `Idea` post.
    +- Platform names are explicitly shown for each scheduled post, not inferred.

### Human-in-the-Loop Workflow (Idea-Specific)

-   **Retry**: Triggered on AI API/parsing errors during `Idea` content generation or platform API failures (System-level failure).
-   **Regenerate**: Triggered by user for poor quality/tone of AI-generated `Idea` variants (Human-level preference).
-   The differentiation is currently inferred from the trigger context, directly impacting the `Idea`'s workflow state.

## Fragile Selectors (for Idea UI/Platform Adapters)

Fix:
- accessibility selectors for Idea management UI.
- semantic targeting for platform interaction via adapters.
- avoid CSS chains in Playwright selectors for `Idea` related actions.


## Session Corruption (for Idea Posting)

Fix:
- isolated browser profiles for each platform used by `Idea` posting.
- backup profiles for quick recovery.
- avoid shared state across `Idea` posting operations for different platforms.


## AI Overreach (for Idea Drafts)

Fix:
- the model supplies only the body: one generation per idea/platform when the
  row is missing, stored in `contents` and never regenerated while that row
  exists (INV-3). Formatting stays deterministic in `content/render.py`.
- a failed generation leaves the idea without that draft and records the
  failure; the next `generate` pass retries. A successful run is a no-op.
- the model never touches browser state, the scheduler queue or platform
  selectors.


## Logging Blindness (for Idea Workflow)

Fix:
- structured logs for every step of the `Idea` lifecycle (creation, scheduling, rewriting, posting, analytics).
- screenshots at critical points of `Idea` posting workflow.
- detailed verification steps for `Idea` publication.

### Silent Platform Exclusion Logging (for Idea Posts)

Platforms excluded from `Idea` posting due to unhealthy status or missing verification must be logged explicitly with context. Include:
- platform name
- idea_id (or post_id)
- exclusion reason

This ensures auditability for platforms silently removed from `Idea` posting queues.

# WEB DEVELOPMENT WORKFLOW

## UI Framework Strategy & Development (Idea-Centric)

The dashboard is a static, dependency-free frontend over the JSON API. There is no
React build and no server-side template engine.

### 1. Design Phase:

-   **API first:** every dashboard action maps to a route under `src/autonomedia/web/routers/`.
    If the UI needs data, add or reuse a JSON endpoint rather than embedding state in HTML.
-   **No templating:** pages live in `frontend/public/index.html`; styles and rendering
    in `frontend/static/app.js`. `src/web/` templates are archived and must not be revived.

### 2. Implementation Phase:

-   **Routes:** create or extend the router for the domain (`ideas.py`, `health.py`);
    register it in `src/autonomedia/web/app.py`.
-   **Frontend:** update `frontend/public/index.html` sections and the matching
    `frontend/static/app.js` handlers. Fetch JSON; never duplicate backend status logic.
-   **Accessibility:** prefer role/label selectors in tests so e2e survives markup changes.

### 3. Testing Phase:

-   **API contract:** unit tests in `tests/unit/` using the FastAPI test client, including
    error paths.
-   **UI behavior:** Playwright e2e in `tests/e2e/use_cases/`, run with Chromium, asserting
    user-visible text and the requests the dashboard issues.
-   **Data binding:** verify the dashboard renders the status and post-history fields the
    API actually returns.

### 4. Integration Phase:

-   **Route registration:** one app (`src/autonomedia/web/app.py`), routers under it.
-   **Environment:** `autonomedia` must start from a clean `uv sync` with defaults.

## Common Pitfalls (Idea-Centric UI Development)

### Wrong Entry Point
-   **Problem:** Adding routes to a second FastAPI app or to a script instead of the
    registered router set.
-   **Solution:** Integrate through `src/autonomedia/web/routers/` and `app.py`.

### Architecture Deviation
-   **Problem:** Reintroducing server-side templates or a JS build step for simple pages.
-   **Solution:** Keep the vanilla dashboard; add an API route instead of a template.

### Duplicate Routes
-   **Problem:** Creating duplicate `/api/ideas` endpoints with conflicting behavior.
-   **Solution:** One router per domain; extend the existing route.

### Missing Tests
-   **Problem:** `Idea` UI or API changes without corresponding tests.
-   **Solution:** Always write tests before/after changes, focusing on `Idea` lifecycle.


# FAILURE MODE: CONNECT BLOCKED BY A PASSKEY PROMPT

**Symptom:** The connect window sits on the platform's "confirm that it's you"
passkey sheet (Threads shows Instagram's "Use face scan, fingerprint or screen
lock"), the operator completes it or dismisses it, and the connection still ends
`uninitialized` with `ConnectTimeoutError: <platform>: login not detected
within <window>s`.

**Cause:** The automation profile is a Playwright Chromium, not the operator's
default browser and not entitled for the macOS platform authenticator, so a
WebAuthn passkey cannot complete there. The probe is not at fault: `sessionid`
never appears because the login never finishes.

**Detection:** `runtime/browser_profiles/<platform>/` has no `session.json`
after a connect, and the roster row stays `uninitialized`.

**Mitigation:** Pick "Try another way" in the window and sign in with the
password plus the emailed or texted code. Never paste credentials into the
runtime, and never copy cookies out of the operator's own browser into a
profile — the profile is the only place a session may live.

---

# FAILURE MODE: COMPOSE INTERRUPT

**Symptom:** The scheduler logs a `ProfileMissing` or a Playwright timeout for
one platform while another platform of the same idea composes fine.

**Cause:** The operator never connected that platform (dashboard Platforms page
or `just connect <platform>`), or the platform re-rendered its composer
mid-typing and the compose selector went stale.

**Detection:**
- `handler.log_event` carries `ProfileMissing: no browser profile at <dir>`.
- The idea still shows the same status. A `ProfileMissing` writes no
  `post_history` row; any other compose exception writes exactly one `failed`
  row with the draft's `content_id`.

**Mitigation:** Connect the platform (dashboard Platforms page or
`just connect <platform>`) and compose again. Composition is idempotent by
nature: nothing was submitted, so retrying cannot double-post. Never "fix" this
by auto-creating a profile or by adding a submit step.

---

# FAILURE MODE: UNRESOLVED BRAND TOKEN

**Symptom:** Publish returns `409` with
`"<platform> draft still contains an unresolved brand token ⟨unresolved:<key>⟩; ..."`.
All drafts counts it in the idea's row and shows it with the text.

**Cause:** The idea body uses `{{brand:<key>}}` with an unknown key, or the
draft was generated before the brand existed. A known brand with no handle for
the platform no longer leaves a marker; it renders the stored baseline hashtag,
and adding the handle replaces it only after a re-render. Stored drafts are
immutable, so a ledger edit alone does not fix existing text.

**Detection:** `GET /api/contents` includes `warnings`; the stored body contains
`⟨unresolved:<key>⟩`. `GET /api/brands/coverage` separately lists active brands
missing a handle for a connectable platform, including brands currently using
the hashtag fallback.

**Mitigation:** Add the missing brand in the Brand Ledger, then **Re-render**
that idea/platform (or `POST /api/contents/<idea>/<platform>/rerender`). The new
spec is unapproved; review and approve it. Add a platform handle before
re-rendering when the hashtag should become an official mention. Never edit the
database row directly and never bypass the gate by retrying.

---

# FAILURE MODE: ACCIDENTAL PUBLISH PATH

**Symptom:** Content is submitted without an approved content row, or more than
once for one content id.

**Cause:** A submit selector or `.click(` on a publish control reintroduced into
`src/autonomedia/platforms/`, a `post()` method on a handler, a scheduler branch
that bypasses `publish_content`, or a second publish path outside
`src/autonomedia/publish/`.

**Detection:**
- `rg '\.click\(' src/autonomedia/platforms` returns a hit.
- `rg -n 'click_publish|PUBLISH_BUTTON' src/autonomedia` returns hits outside
  `publish/`.
- `rg 'def post\(' src/autonomedia` returns a handler method.
- `post_history` has more than one `published` row for one content id, or a
  `published_url` no `/api/contents/{id}/publish` or live tick explains.

**Mitigation:** Handlers implement `compose(content, options)` only. Publishing
goes through `check_publish_ready -> claim_content_for_publish -> run_publish ->
finish_publish_attempt` in `src/autonomedia/publish/run.py`. If an attempt is
ambiguous, close it as `needs_review`, set the halt and never retry
automatically.

---

# FAILURE MODE: PUBLISH AFTER A SUCCESSFUL CLICK

**Symptom:** The post exists on Mastodon but the idea is `needs_review`, or the
API returned `429`/`409` and the operator posted manually anyway.

**Cause:** The permalink/timeline proof timed out after the click, or the operator
retried outside the runtime.

**Detection:** `post_history.status IN ('published','needs_review')` and
`published_url IS NULL` for the review case; the screenshot shows the post or
the composer.

**Mitigation:** Treat `needs_review` as terminal for the runtime. Inspect the
screenshot and look on the platform. If the post is there, open it, copy its
address, and record it: in All drafts open the idea, choose the platform and press **Record the real
link** (or `uv run autonomedia-ideas record-link <content_id> <attempt_id>
<url>`). The attempt becomes `published` with that link, paced from when it
went out, and a `publish.link_recorded` event keeps the old state. The same
button reads **Correct the link** on a published attempt whose link points at
the wrong post. Only a post link on the platform's own site is accepted, and
an attempt that clicked nothing (`failed`, `needs_auth`) has no post to link.
The platform halt stays until you clear it. Do not re-run publish for the
same idea: the claim and the partial unique index are there to prevent a
double post.

---

# IMPORTANT ARCHITECTURAL WARNING

Do not accidentally build:
- Hootsuite clone
- LangChain maze
- autonomous swarm system
- recursive self-improving agent

Build:
- operationally reliable publishing infrastructure.

# DEVELOPMENT REVIEW RULES

If the review fails, the agent must abide by these rules when applying fixes:

1. **The Spec is Law:** You cannot change the `docs/specs/` or `docs/verifications/` files to make the tests pass. If the code cannot meet the spec, the code is wrong.

2. **Surgical Edits Only:** Do not rewrite entire files to fix a minor issue. Use the `edit` tool to specifically target the broken lines.

3. **Iron Law of Debugging:** If tests are failing, diagnose the root cause *before* changing code. Form a hypothesis, and test one hypothesis at a time.

4. **Run Tests After Every Fix:** You must run `just test` and verify the `exitCode` before deciding a revision is complete.
# VERIFICATION PROCEDURES (CURRENT)

Earlier milestone protocols (M18S5 and the React dashboard era) are history, not
instructions: the React app and `src/web/` templates were archived in INC-09. Use the
commands below.

```bash
# Full default suite (unit + AI)
uv run python -m pytest -q

# Integration on the real SQLite file facade
uv run python -m pytest tests/integration -q

# Browser e2e (needs Chromium: uv run playwright install chromium)
uv run python -m pytest tests/e2e/use_cases -q

# Static gate
just check

# Single-file and collect-only gates
just test-file tests/unit/test_scheduler_retry.py
just test-collect tests/unit/test_scheduler_retry.py
```

Historical artifacts live in `docs/archive/`, `_archive/`, and the plans under
`plans/`. Do not treat their file paths as live.

## Scope Gate

`just graph-scope-check 'src/,tests/,justfile'` runs `scripts/checks/scope_gate.py`,
which parses `git status --porcelain -z` and fails on any changed path outside the
declared allowlist. Declared entries ending in `/` are directory prefixes; other
entries must match a file exactly. Staged renames contribute both the old and the
new path, and untracked files are checked too. `.omp/graph/` and `.omp/worktrees/`
are ignored.

The previous implementation queried a Ladybug graph for `DECLARES`/`CALLS` edges
that the skeleton importer never created, and it mis-parsed staged renames. It could
not fail for the cases that mattered, so the graph is no longer part of the gate.
Declare every directory you will touch honestly; the gate is a tripwire, not a
proof.

## Mutation Baseline

`just mutate` runs mutmut 3 over the `src/autonomedia/core/database/` package only, because
mutmut 3 skips FastAPI-decorated functions and constants-only modules. Baseline
recorded 2026-12-11: 155 killed, 21 without tests, 8 survived, remainder skipped.
There is no pass/fail threshold; the command is a smoke oracle. If a change touches
`database.py`, compare `mutmut results` against that baseline and explain any new
survivor rather than assuming green.

## State Plane and HITL Mode

`.omp/run_state.json` and `.omp/work_ledger.json` are the state plane. `run_state`
supports `ACTIVE` with `active_increment`, `active_worktree`, and lease fields, but
the INC-01..INC-17 run was human-in-the-loop: it stayed `IDLE` between increments
and every lease field remained null. Nothing in the runtime enforces a lease.
Until an increment actually exercises acquire/release, treat `run_state` as a
reporting record, not a lock, and do not schedule two writers against one worktree.
