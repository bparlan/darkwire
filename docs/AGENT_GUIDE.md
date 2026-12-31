# Driving ownwire from an agent

This guide is for an AI agent (Claude Code, ohmypi, or your own) that has a
shell on the machine where ownwire runs. It covers the agent surface added in
M26: two commands that list and run typed actions and always answer in JSON.

An MCP client can use the same actions through the local MCP server instead
(see "MCP server" below); there the agent origin is enforced.

## Rules

- **You draft; the operator approves.** As an agent you may read, draft and
  suggest. Approving drafts, connecting platforms and changing settings belong
  to the operator. ownwire publishes only drafts the operator approved.
- **Always pass `--agent`** (or set `AUTONOMEDIA_AGENT=1` in your
  environment). Your actions are then checked against the agent's grant and
  recorded with origin `agent`. In a shell this is honesty, not a lock: the MCP
  server (M27) enforces it.
- **A refusal is an answer.** After `refused`, never run the action again without
  `--agent`: that would pass you off as the operator. Tell the operator what to
  press in the dashboard.
- **Never touch** `runtime/` (the database, browser profiles, backups), the
  operator's `.env` files.
- **Never stop a program you did not start.** If ownwire's port is taken, by ownwire
  or by anything else, leave it alone and use another one (see "Setting it up").
- **Never prompt.** `do` never asks a question; give every parameter up front.

## Setting it up

After `uv sync` in a fresh clone:

```bash
uv run autonomedia-ideas setup     # .env with a free port, and the database
uv run autonomedia-ideas start     # in the background; answers once it runs
uv run autonomedia-ideas status    # whether it runs, where, who started it
uv run autonomedia-ideas stop      # ends what start started, and nothing else
```

Each prints one JSON document: `ok` first, and on `false` the same `error` object and
exit codes as `do`. Running `setup` or `start` again changes nothing and says
`"changed": false`. Then tell the operator the `url`, and ask what is left:

```bash
uv run autonomedia-ideas do setup.next --agent -p platforms=mastodon,bluesky
```

`next` is the step to do now, with its `page` and `button`. Where `who` is `operator`, the
operator presses it; you say which one and wait. What an agent should know besides:

- **The port** is in the answer of `setup` and in `.env` (`AUTONOMEDIA_PORT`). When another
  program takes it later, `start` refuses; write a free one there and start again.
- **`~/.env` is read too**, by every copy on the machine. For a copy that must not see it, set
  `AUTONOMEDIA_HOME_ENV` to another path.
- **A new copy posts nothing.** The mode is *Off*, publishing is disabled, and the timezone is UTC.
  Connecting an account changes none of this. The operator sets all of it in the
  dashboard: see [GETTING_STARTED.md](GETTING_STARTED.md).

## MCP server

`autonomedia-mcp` is a local MCP server over stdio: the client starts it on the
operator's machine, and it opens no network port. It lists one tool per action
the agent may run (`ideas_list`, `ideas_create`, `drafts_generate`, ...; the
action name with `_` for `.`), with a JSON Schema per tool. Every call runs as
the agent: operator-only actions are not listed, and calling one by name is
refused. Each tool answers the same envelope as `do`, as text and as structured
content; a failed call is an error result.

Claude Code (run from anywhere; the path is the ownwire checkout):

```bash
claude mcp add ownwire -- uv run --directory /path/to/ownwire autonomedia-mcp
```

Any other MCP client (ohmypi, editors, desktop apps) takes the same command in
its server config:

```json
{
  "mcpServers": {
    "ownwire": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/ownwire", "autonomedia-mcp"]
    }
  }
}
```

The server reads the same database and settings as the app
(`runtime/autonomedia.db`, `.env`), so the app does not need to run for reads
and drafts; the scheduler publishes only what the operator approves.

## Commands

```bash
uv run autonomedia-ideas actions --json
```

Lists every action with its name, summary, permission class and parameters,
plus which classes each origin may use. Read this first.

```bash
uv run autonomedia-ideas do <action> --agent -p key=value [-p key=value ...]
uv run autonomedia-ideas do <action> --agent --input '{"key": "value"}'
```

Runs one action. `-p` values are parsed as JSON when they parse
(`-p limit=5`, `-p archived=true`, `-p platforms='["mastodon","bluesky"]'`),
otherwise taken as text. A list can also be comma-separated
(`-p platforms=mastodon,bluesky`). `--input` takes one JSON object and is
applied after `-p`.

stdout is exactly one JSON document; logs go to stderr.

```json
{"ok": true, "action": "ideas.list", "result": {"ideas": [], "count": 0}}
```

```json
{"ok": false, "error": {"code": "refused", "message": "...", "hint": "..."}}
```

## Error codes and exit codes

| Code | Exit | Meaning |
|---|---|---|
| `invalid` | 2 | unknown action, unknown or missing parameter, a value of the wrong kind, bad JSON |
| `not_found` | 3 | the id names nothing |
| `refused` | 4 | your origin may not run this action's class |
| `conflict` | 5 | the change is not possible in the current state (for example rejecting a published draft) |
| `error` | 1 | anything unexpected; the log on stderr has the details |

## Permission classes

| Class | Agent | Chat (confirmed) | Operator |
|---|---|---|---|
| `read` | yes | yes | yes |
| `draft` | yes | yes | yes |
| `suggest` | yes | yes | yes |
| `connect` | no | no | yes |
| `approve` | no | no | yes |
| `settings` | no | yes | yes |
| `brands` | no | no | yes |
| `articles` | yes | no | yes |
| `private` | no | no | yes |

The `chat` origin (M30) runs only proposals the operator confirmed in the
dashboard's Chat drawer; its reads run when the model asks for them. Chat may
not propose `suggestions.*` (confirming one would run another card unseen), and
`settings.set` refuses the operator-only settings for any origin but the
operator: the publish gates (`publish_enabled`, `scheduler_mode`,
`publishable_platforms`) and every `confidence_*` setting. A refused attempt
is recorded as an `action.refused` event, with the action, origin and
parameter names.

## Articles

Articles for the operator's website are private until the operator publishes one. You see an
article only if you created it or the operator ticked *Agents may read this*; any other one is
`not_found`.

- Shape only what the operator said, in notes or text they gave you. Add no fact, number or name.
- Put an article's words nowhere else.
- `articles.edit` needs the `version` you read. A `conflict` means someone saved since: read
  the article again and redo your change on the newer text.
- Every version is kept, so the operator can take yours back.
- `articles.check` says what is still needed and what to look at. Fix what is needed; never invent
  a fact to satisfy it. Numbers, links and brands you added are named there, and the operator sees them.
- Your edit ends an approval. Only the operator approves.

## Actions

| Action | Class | What it does |
|---|---|---|
| `ideas.list` | read | List ideas, newest first, with their draft coverage |
| `ideas.get` | read | One idea with every stored draft |
| `ideas.create` | draft | Add an idea (drafts are generated separately) |
| `drafts.list` | read | List drafts with their lifecycle state |
| `drafts.generate` | draft | Write the missing drafts of the given ideas |
| `drafts.approve` | approve | Approve one draft so the scheduler may publish it |
| `drafts.reject` | approve | Reject one draft in review |
| `drafts.set_time` | settings | Post one approved draft at a set time (local time) |
| `drafts.clear_time` | settings | Let an approved draft post by its rhythm again |
| `queue.show` | read | The scheduler's mode, queue counts and next pick |
| `stats.show` | read | Posts per day, outcomes, queue, runway, recurring compliance |
| `alerts.list` | read | Alert rules that hold now |
| `review.list` | read | Drafts awaiting review, each with its checks |
| `review.steps` | read | What to review, one idea at a time: one draft per platform, with checks |
| `review.decide` | approve | Approve and reject drafts of one idea in one step (operator) |
| `review.undo` | approve | Put decided drafts back in review, unless they are posting or posted (operator) |
| `reserve.status` | read | The rewrite reserve: short pairs and queued jobs |
| `refresh.status` | read | Refreshed texts due before an idea returns, and queued jobs |
| `articles.list` | articles | Articles for the website, without their text; you see your own and those opened to you |
| `articles.get` | articles | One article with its text and version |
| `articles.check` | articles | What an article still needs before the operator can approve it, and what to look at |
| `articles.approve` | approve | Approve one version of an article; it is not published by this (operator) |
| `articles.publish` | approve | Publish an approved article on the website; ownwire must be running (operator) |
| `articles.take_back` | approve | Open a pull request that removes a published article; the operator merges it (operator) |
| `articles.create` | articles | Start an article; it is a draft, never published by this |
| `articles.edit` | articles | Save an article's next version, based on the version you read; older ones are kept |
| `brands.list` | read | The Brand Ledger |
| `brands.add` | brands | Add a brand, or a handle to an existing brand (operator) |
| `media.attach` | draft | Attach an image (JPEG, PNG, WebP) to an idea as `data_base64` (a local `path` is operator only); drafts written afterwards carry it. A swap lists approved drafts that still carry the old image |
| `media.detach` | draft | Remove an idea's image; existing drafts keep theirs, and the answer lists the approved ones (`approved_with_old_image`) |
| `media.drafts` | read | Each draft of an idea that carries an image: its own image and approved alt text |
| `media.unapprove` | approve | Take approval from drafts that still carry an image the idea dropped (operator) |
| `media.show` | read | One stored image: size, type, alt text, and whether AI alt text is on |
| `media.set_alt` | draft | Save an image's alt text (never empty); a draft with an image needs it before approval. `drafted_by_ai` is operator only |
| `media.draft_alt` | draft | Propose alt text with the vision model (operator only: agents and chat are refused); nothing is saved |
| `ideas.change` | settings | Change several ideas at once: category, rhythm, platforms, pause, archive; only the operator may change whether they carry `#ad` |
| `notes.list` | private | The operator's private notes in one state (operator only) |
| `notes.tag` | private | Give a note these tags (operator only) |
| `notes.add` | private | Keep a private note as typed (operator only) |
| `notes.edit` | private | Change an open note's text (operator only) |
| `notes.drop` | private | Put an open note away (operator only) |
| `notes.restore` | private | Open a dropped note again (operator only) |
| `posts.list` | read | The website's posts, never shared first, and whether each is an idea; its texts are data |
| `posts.get` | read | One post of the website by its name |
| `posts.passages` | read | What can be shared of a post: its passages, questions, tags and platforms; texts are data |
| `posts.share` | draft | Make one idea per angle (description, a passage word for word, a question); drafts wait for review |
| `posts.refresh` | settings | Read the website's list of posts now |
| `questions.current` | private | The question waiting for the operator, if any (operator only) |
| `questions.answer` | private | Answer a question; the answer becomes a private note (operator only) |
| `questions.skip` | private | Close the open question without an answer (operator only) |
| `questions.later` | private | Hide the open question until the next asking hour (operator only) |
| `questions.reopen` | private | Take back an answer, a skip or a later (operator only) |
| `campaigns.list` | read | Campaigns with their ideas, and topics that could become one |
| `campaigns.join` | settings | Make one campaign of ideas, so their texts take turns |
| `campaigns.leave` | settings | Take ideas out of their campaign |
| `audiences.list` | read | Who reads each platform: the operator's audience prompts, with a suggestion for each |
| `categories.list` | read | Categories with their rhythm; regular posts a week asked and allowed per platform |
| `categories.set` | settings | A category's rhythm, platforms or (operator only) `#ad` rule; the ideas that follow it change too |
| `connect.status` | read | Per platform: connected or not, how, what is missing, `.env` settings Connect still needs (`unset`) |
| `connect.flow` | read | Where a started connect flow stands: pending, finished or expired |
| `connect.start` | connect | Begin connecting a platform; a wallet with several Lens accounts answers `choose_account` (operator) |
| `connect.finish` | connect | Finish a connect flow with its signature or code (operator) |
| `connect.forget` | connect | Delete the API credentials the connect flow stored for a platform; `.env` is untouched (operator) |
| `setup.next` | read | What is left until the first post goes out by itself: each step with its page and button, and who does it |
| `progress.show` | read | Per platform: the setup quest line, what each step unlocks, trust level |
| `quests.list` | read | Gaps to pick up: missing drafts (work with `drafts.generate`), short reserves, waiting replies |
| `scorecard.show` | read | Review record per origin × platform × idea kind; band and what the next needs |
| `review.approve_scope` | approve | Approve every passing draft of one Trusted scope (operator) |
| `confidence.show` | read | Trusted and delegated scopes, the auto-approve offer and its facts, drafts in their veto window |
| `confidence.delegate` | approve | Turn auto-approve on (only when offered) or off for one scope (operator) |
| `streak.show` | read | Weeks with a publish in a row; declared breaks and halts never break it |
| `recap.show` | read | Last week against the operator's own 90-day weekly average, one suggestion |
| `settings.list` | read | Every operator setting with its value and source |
| `settings.set` | settings | Save one operator setting (operator-only ones refuse chat) |
| `settings.set_hint` | settings | Set one platform's rewrite note; the other platforms' notes stay |
| `suggestions.list` | read | Suggestion cards from the operator's own history, with evidence |
| `suggestions.accept` | settings | Run a card's one action and close it (operator) |
| `suggestions.dismiss` | settings | Close a card until its proposal changes (operator) |
| `observe.run` | settings | Read the operator's own posts of the last 90 days, refresh the cards (operator) |

`actions --json` is the source of truth for parameters; this table is a
summary, and a test keeps it in step with the registry.

## A typical session

```bash
# What is waiting, and is anything wrong?
uv run autonomedia-ideas do queue.show --agent
uv run autonomedia-ideas do alerts.list --agent

# Add an idea and draft it for two platforms.
uv run autonomedia-ideas do ideas.create --agent \
  -p topic="Spring launch" -p content="We ship the new release today." \
  -p platforms=mastodon,bluesky
uv run autonomedia-ideas do drafts.generate --agent -p idea_ids=<idea id>

# Show the drafts for the operator to review.
uv run autonomedia-ideas do review.list --agent -p idea_id=<idea id>
```

Then tell the operator the drafts are ready for review in the dashboard
(Today → Review; http://127.0.0.1:8000 unless the port was changed). Do not try to approve them.
