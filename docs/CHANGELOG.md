## [Unreleased]

## [0.69.0] - 2027-01-01

*All drafts* has one row per idea (M50S6). No schema change.

### Changed
- **All drafts:** a row is an idea, with its platforms coloured by state and a count of its texts. Open it for a button per text, and the chosen text
  with its checks and actions. Pressing a platform's mark opens that text at once.
- The idea stays open after you approve, pause or edit a text, so the next platform is one press away.
- On a phone the text fits the screen.
- The logo in the left panel stands higher, and the line above it beside the dot of its i.
- **One look for every control:** buttons have one font and three heights (menu, normal, small in tables and lists), a chosen button looks like the
  open page in the menu, fields are as high as the buttons beside them, and a key is drawn the same everywhere. *New idea* and *Find* look like the menu.
- No more purple text, such as the checks of a text in Review.

### Added
- A line says so when there are more than 500 texts and not all are shown.

## [0.68.0] - 2027-01-01

Pages use the width of the window (M50S4). No schema change.

### Changed
- **Settings:** the advanced settings stand in columns, like the others.
- **Side by side** where there is room: the texts in Review, notes, audiences, the setup steps, *This week* and *Quests*, categories and their
  table, the scheduler's facts. Comparing an old text with a new one, and editing, still take the whole width.
- The logo in the left panel is in small letters. The message screen under it is larger, and so is its text.
- Results show platforms by name and no ids.
- **Left panel:** the buttons have one height, *Needs you* and *Next* too. The logo stands closer to the line above it, and its o and w closer together.
- Chat opens with **h**; **c** now opens the Calendar.

### Added
- **Themes**, in *Settings*: ownwire black (as before), Monokai Pro Light and Dracula. The choice is saved with ownwire, so every device shows it.
- **Shortcut letters,** written on the buttons. Menu: **t** Today, **l** Library, **c** Calendar, **i** Inbox, **s** Setup. Tabs of the open page: Shift and
  the letter on the tab.

### Fixed
- An empty box on *Suggestions* when there is nothing to suggest.
- Hard-to-read purple text on *Suggestions*; a cut-off column in *Results*; a cut-off sentence on an empty *Brand Ledger*.

## [0.67.1] - 2027-01-01

### Fixed
- `/review` in Telegram said nothing between 22 and 8 o'clock. Now it shows the next text at any hour, and goes on with the others for an
  hour; *Later* ends that.

## [0.67.0] - 2027-01-01

Telegram asks, tells and lets you decide (M45S4, M45S5). No schema change. Each part has its switch in *Settings*, under *Telegram*.

### Added
- **The daily question** also comes to your bot. Reply, or just write right after it: that is your answer, kept as a private note. *Later*, *Skip* and
  *Undo* are buttons. It may quote your own note or post, never other people's words.
- **Alerts:** the bot tells you once when something needs you, for example a failed post or a platform that signed out.
- **Approve texts in Telegram:** one waiting text at a time, word for word, with *Approve*, *Drop* and *Later*, and *Undo* until it is posted.
  Platforms with the same words are one message. Texts come between 8 and 22 o'clock. This is **off** until you turn it on; an agent cannot.
  Texts with a failed check, a picture or more than 3,500 characters stay in Review.
- `/review` asks for the next text now, `/call` keeps what a call taught you.

## [0.66.0] - 2027-01-01

Fast, calm, predictable (M50). No schema change.

### Added
- **+ Add a text** on an idea's page: another text on the same topic, in other words or another language. It takes the idea's platforms, link
  and rhythm, and the texts take turns.
- A small **?** beside a page's title. Point at it and the screen on the left explains the page; press it to keep the text open.

### Changed
- **Calendar:** a post you move is in its new place at once; the page no longer waits for the server. The other posts keep their day and
  window. If one has to give way, for example because LinkedIn takes one post a day, ownwire says which one and where it goes. One undo
  takes all of it back.
- A move looks for a time that disturbs nobody. On a day that is full it says so instead of trying.
- The Calendar and *Next posts* open at once, and are worked out again only when something changed. Working them out takes less time.
- The menu and the tabs look like buttons and are easier to hit.
- Less on every page: explanations are behind the **?**, tables show no internal ids, and the warning about posting through the browser
  appears only when a platform does.
- The suggested audiences for LinkedIn and Mastodon ask only for what your text says. The first ones led the AI to invent a problem
  or a lesson. An audience you saved stays as it is.
- The one for Mastodon adds no thought of its own, asks a question only where your text does, and keeps hashtags as you wrote them.

## [0.65.1] - 2026-12-31

### Added
- A copy on a server can use the AI: the container now takes `FREELLMAPI_BASE_URL`, `FREELLMAPI_API_KEY` and `FREELLMAPI_MODEL`.
  AI writing stays off there until you set `AUTONOMEDIA_LLM=on`.

## [0.65.0] - 2026-12-31

Each platform can have its own readers (M49S1). Schema v35 (one new table); going back needs the backup made before it.

### Added
- **Audiences**, a new page in Setup: who reads each platform, in up to 400 characters. All nine have a researched suggestion;
  use it, change it, turn it off, or bring back an earlier version. None is on until you save it.
- A platform with an audience gets its own text, in new ideas, new versions and refreshed texts. The others go on sharing one short
  and one long text. Texts you have stay as they are.
- With the AI off, audiences can be saved but change nothing.
- The read action `audiences.list` for agents. Only you can change an audience.

## [0.64.0] - 2026-12-31

Weak texts are caught before they go out. No schema change.

### Added
- **Cut-off texts:** Review says when a text stops in mid-sentence ("to subscribe to new..."), and shows where. Such a text is not
  approved together with others or by itself; you can still approve it on its own. A rewrite that ends like this is not kept.
- *All drafts* and an idea's drafts show the same as a warning, also on texts approved earlier.

### Changed
- A text counts as posted before when its words are the same. One more space, capital letters or `#ad` no longer make it a new
  text, so it waits 60 days like any repeat, and does not go to X again.

## [0.63.1] - 2026-12-31

### Fixed
- *Setup* on the Suggestions page showed the platforms you turned off like the others, with every step done. Now it shows the
  steps only of those turned on, with when each was last checked; the others stand in one line, connected or not.
- *Checked* no longer stays done when the account is not connected any more, there and in the first-post list on the card.

## [0.63.0] - 2026-12-31

A first start without guessing, for people and for the agents that help them. No schema change.

### Added
- **Commands for this copy:** `autonomedia-ideas setup` (`.env` with a free port, and the database; what exists stays),
  `start` (in the background, answers once it runs), `status` and `stop` (ends only what `start` started). Each prints one JSON answer.
- **What is left:** the read action `setup.next` lists every step until the first post goes out by itself, for the platforms
  you chose, with the page, the button and who does it.
- **Post here:** after connecting an account, one button posts through the connection, turns the platform on and checks it.
  Connecting alone still switches nothing on.
- **Today** asks once for your timezone, with your browser's as the answer. Until then every time is UTC.

### Changed
- On Mastodon, Bluesky and Threads, *Connect* opens the official way at once. The sign-in through a browser window is called
  *Browser sign-in*.
- A new copy starts with no platform turned on (`PUBLISH_PLATFORMS=none` in `.env.example`), and Today says so. It had
  Mastodon on before it was connected. Copies you have keep what they have.
- When another program uses the port, ownwire says so in plain words and ends. It never takes the port from it.
- `ideas.create` answers with the idea's id, topic and platforms; `ideas.get` has the whole record. `init-db` says one line.

## [0.62.1] - 2026-12-31

### Fixed
- Texts for Mastodon lost their last full stop; an ellipsis lost one of its dots. Now they end as written, as on the other
  platforms. Texts already stored stay as they are; *Re-render* writes one again.

### Changed
- The agent guide says how to set ownwire up, that a refusal is final, and that an agent never stops a program it did not start.
  Its examples and the skill file use the name *ownwire*; an MCP server you added as `darkwire` keeps working.
- *Getting started* names the modes as the page does, and says that the mode starts as *Off*.
- The cache files in `.pi/` are no longer part of the repository.

## [0.62.0] - 2026-12-31

### Added
- **The screen explains every page:** each button, field and link of the Library, Calendar, Inbox, Setup and Chat, and
  those in the dialogs. A setting is explained by its own text.
- **Fast writing:** a text on the screen appears letter by letter, line by line, in 0.4 seconds at most. An error stands there
  at once, and so does everything when your computer is set to reduce motion.

### Changed
- The screen stays bright beside an open dialog.
- Going from one button to the next no longer shows the state in between.

### Fixed
- What just happened (*Kept as a note*) was replaced by an explanation when the page moved under a still mouse or put the
  cursor into a field by itself.
- In a low window the text of the screen was too large, and long explanations were cut off.
- After an undo the screen says *Undone*. It still said *Press z to undo*.

## [0.61.0] - 2026-12-31

### Added
- **The screen** at the foot of the left panel, in large letters: what just happened, what the control under the mouse does,
  and how things stand. It replaces the bar at the bottom. In a narrow window it stays at the bottom.
- An icon for the browser tab: a thin *w* across a bold *o*.
- A new note can take its tags with it. The tags in use are offered while you type; a click adds one.

### Changed
- The version and the maker stand under the screen.
- *Add tags* stands beside a note's other buttons, and the row of tags is there before the first tag.

### Fixed
- *All drafts* asked the server about the last post of every draft when it opened. Now it asks when you open a row.
- Searching notes no longer asks Telegram for its state each time.

## [0.60.0] - 2026-12-31

Irregular times, notes you can find again, and a bar that explains the buttons. Schema v34 (`note_tags`); the
database migrates on the next start, after the automatic backup.

### Added
- **Irregular times:** posts no longer go out on the dot. Each platform starts up to 40 minutes into a posting window,
  another minute every day, and the pauses between posts vary too. The Calendar and *Next posts* name the real
  minute. *Irregular times* in Settings, under *Advanced*, changes it; 0 turns it off. A post with a set time keeps its time.
- **Notes:** search by words (*istanbul* finds *İstanbul*), and your own tags to filter by. `notes.tag` on the command line.
- **The help bar:** the large line at the bottom says how things stand. Point at a button, or reach it with the
  keyboard, and it says what the button does. Today and Review are explained; the other pages follow.

### Fixed
- *Owes first post* in the Scheduler shows only where the text can go out, not on paused texts or platforms that are off.
- A gap of 0 between posts is no gap, also when the computer's clock was set back a little.
- The forecast looks at the minute a post is due, not every 15 minutes.

## [0.59.2] - 2026-12-30

### Fixed
- The Ideas page follows the same rule as Review. *Needs review*, the count above the list and the *Review* button
  show only where a text really waits, so the button no longer opens an empty Review. Paused ideas say *paused*.
- An idea no longer says *failed* because of an old attempt after later posts went out.
- Live with publishing off says *LIVE, BUT LOCKED*, in the left panel, the activity bar and Settings.
- A locked setting says why, and what unlocks it. The texts no longer assume that the values are in a `.env` file.
- A platform you turned off says *off* in the left panel, also while publishing is locked.

## [0.59.1] - 2026-12-30

### Fixed
- *Fresh posts left* counts at the pace your ideas really go out (M47), not at the daily cap: nine texts that last a
  month no longer show as a day and a half.

## [0.59.0] - 2026-12-30

Even days (M47), and the new name. Schema v33 (`ideas.right_away`); the database migrates on the next start,
after the automatic backup.

### Added
- *Repeats* has two choices for a one-shot idea: *Once, over a week* and *Once, right away*.
- `SECURITY.md` and `CONTRIBUTING.md`.

### Changed
- An idea covers its whole interval: nine posts in four weeks are one about every third day, not nine days in a
  row. Several ideas share the days. Set times and **Publish now** work as before.
- An interval you chose no longer grows, as long as the platform has room for what its ideas ask.
- An idea is on all its platforms within about four weeks, also when it repeats more slowly.
- One-shot ideas go out over a week, also those approved before this version.
- A new idea is no longer overdue at once: its longest gap counts from the approval.
- One refreshed text serves all platforms of its length for the whole interval.
- The program and its documents say **ownwire** instead of Darkwire. The repository, the container, the commands
  and what other services see keep their names for now.

## [0.58.2] - 2026-12-29

### Added
- `just preview`: the real program with sample data and a pretend world, at http://127.0.0.1:8010. Posts,
  replies, the website and Telegram are pretend, and the program cannot reach the network. `just preview
  fresh` starts again; `just preview FILE` shows a copy of a backup.
- Documents: `docs/research/2026-12-29_OPEN_SOURCE.md`, the draft spec for even days (`docs/specs/M47S1.md`), two ideas in
  `docs/ideas/`, and what comes next in the roadmap.

### Fixed
- The question before going live said "Nothing is due in the next 7 days" while the times were still being
  worked out. It now names the next post, or says that one may go out at once.

## [0.58.1] - 2026-12-29

### Changed
- Telegram: when the bot asks what you think of a link or of someone's words, your next message is the
  answer and joins that note. **Keep it separate** undoes that. It holds for 10 minutes, and not for
  another link, a forwarded text or a text of 500 characters or more.

## [0.58.0] - 2026-12-29

The Telegram inbox (M45S1). Schema v32.

### Added
- Your own Telegram bot: what you send or forward to it becomes a private note. **Notes → Connect
  Telegram** makes a link that works once; nobody else is heard. It needs `TELEGRAM_BOT_TOKEN`.
- Notes keep other people's words apart from yours, with their name. Only your own words can become an
  idea or an article. For a long pasted text you say whose it is, in Telegram or on the page.
- Answer a message to add to its note, edit it to correct the note. Long texts Telegram cut become one
  note again.
- An alert on Today when Telegram could not be read for 6 hours.

## [0.57.2] - 2026-12-29

### Added
- Posts to Mastodon and Bluesky say which language they are in, English or Turkish, told in code
  from the text without its links, mentions and hashtags. When it is unclear, nothing is sent.

### Changed
- While publishing is locked, the left panel says how many platforms are connected and that they
  are grey because of the lock. A grey platform reads "not posting" instead of "off".

## [0.57.1] - 2026-12-28

### Fixed
- The 7-day preview and the calendar left out every platform connected in the dashboard
  (Mastodon, Bluesky, Threads) and every draft with an image, because the preview's copy of the
  database had neither the access files nor the images. The scheduler itself was right.

## [0.57.0] - 2026-12-28

A closed container for a server (M44S1). No schema change.

### Added
- `Dockerfile` and `compose.yaml`: no port, no browser, no secret inside, its own user,
  read-only program files, limits. Publishing is locked off until you unlock it.
- `AUTONOMEDIA_SOCKET`: serve on a Unix socket in a private folder instead of a port.
- `AUTONOMEDIA_PLACE` and `autonomedia-ideas move-out`: hand a database over to another machine.
  The copy left behind publishes nothing. The dashboard shows which copy you look at.
- `python -m autonomedia.web.ping`, a health check; `just container-check`, also in CI.

### Changed
- "Live" counts only on the machine where you switched it on. A copied database rehearses.
- A platform that needs a browser says so where none is installed.

## [0.56.0] - 2026-12-25

Publish an article on your website (M43S3). Schema v31 (`article_posts`); the database migrates
on the next start, after the automatic backup.

### Added
- *Publish* on an approved article: a pull request with one new file in your site's repository,
  merged once the site's own check passed on that exact commit, and proven on the live page.
- The page shows how far it is. *Stop* works until the merge, *Look again* goes on with one that
  got stuck, *Take back* opens a pull request that removes it. Today says when one needs you.
- Cut off at any step, it goes on where it was and publishes once.
- Setting *Your website's repository* and `SITE_GITHUB_TOKEN` in `.env`: `docs/PLAYBOOK.md`,
  *Publish an article*.
- `/api/articles/{id}/publish`, `/post`, `/look-again`, `/stop`, `/take-back`; actions
  `articles.publish` and `articles.take_back` (operator only).

## [0.55.0] - 2026-12-25

Check, approve and rehearse an article (M43S2). Schema v30 (`articles.approved_*`,
`site_posts.categories`); the database migrates on the next start, after the automatic backup.

### Added
- *Before it is published* under every article: what is still needed, and what to look at.
  Plain rules, compared with the posts on your site; no model.
- *Approve* one version. Any later change, by you or an agent, needs a new approval.
- *Rehearse* writes the file as it would be published today, on this computer only.
- When an agent worked on an article, the numbers, links and brands it added are named.
- The site's list may name each post's categories; they are then compared too.
- `/api/articles/{id}/check`, `/approve`, `/unapprove`, `/rehearse`; actions `articles.check`
  and `articles.approve` (operator only).

Nothing is published from there yet: that is M43S3.

## [0.54.0] - 2026-12-25

Articles for your website: write, import, export (M43S1). Schema v29 (`articles`,
`article_versions`); the database migrates on the next start, after the automatic backup.

### Added
- *Library → Articles*: write in Markdown with a preview beside it. Every saved text is kept
  and can be opened again; a save never writes over a newer version.
- *Make an article* on an open note; *Import a file*, *Export* and *Read a file* for writing in
  your own editor, with the header the website uses.
- Agents may draft and edit articles, their own and those you open to them. Chat and
  Darkwire's own model get none.
- `/api/articles`; actions `articles.list`, `articles.get`, `articles.create`, `articles.edit`;
  permission class `articles`.

### Changed
- AI policy (`AGENTS.md`): an agent may shape an article from the operator's own words, adding
  no fact, number or name.

Nothing is published from there yet: checks and approval are M43S2, publishing M43S3.

## [0.53.0] - 2026-12-25

Share a post of the website (M42S2). No schema change.

### Added
- *Share* on every site post: its description, a passage you pick, a question it answers.
  Each becomes a one-shot idea with the post's link and up to 3 hashtags; the drafts wait
  for review. From the second idea on they are one campaign.
- A post marked as not for sharing is refused for everyone, also the command line.
- Drafts that link to a post which left the site are held until it is back.
- Review marks numbers, links and brands the model added to a shared post, as it does for
  ideas from notes.
- `GET`/`POST /api/site/posts/{name}/share`; actions `posts.passages`, `posts.share`.

### Fixed
- An English text that names Ayşe or İstanbul no longer counts as Turkish.

## [0.52.0] - 2026-12-25

The website's posts in the Library (M42S1). Schema v28 (`site_posts`); the database
migrates on the next start, after the automatic backup.

### Added
- *Library → Site posts*: the posts of your own website, never shared first, with search and
  filters for language and section. It opens on English posts that can be shared.
- Setting *Your website* (`SITE_URL`). Darkwire reads its public list, `/blog.json`, once a
  day and on *Refresh*. Only the operator may change it.
- A list that cannot be right (another version, empty, most posts missing) changes nothing;
  the page says why.
- `/api/site/posts`, `/api/site/refresh`; actions `posts.list`, `posts.get`, `posts.refresh`.

Nothing is shared from there yet; that is M42S2.

## [0.51.0] - 2026-12-24

Follow-ups, questions from reactions, and only what you said (M41S3; M41 is complete).
Schema v27 (`questions.note_chars`, `ideas.post_language`); the database migrates on the
next start, after the automatic backup.

### Added
- A short answer gets one more question, never two. Its answer joins the same note.
- Questions about a post that got a thoughtful reply, or far more reactions than usual.
- Review marks numbers, links and brands that the model wrote and you did not say, for
  ideas made from a note. Such a draft needs a look before it can be approved.
- Review shows your note beside a new text, with the question it answers.
- *New idea* asks which language to write the posts in when the text is Turkish. Code
  checks the reply's language and asks the model again when it is wrong.

### Changed
- The model is told to keep to the language of the text, and for ideas from notes to keep
  your wording.
- `POST /api/questions/{id}/answer` and `questions.answer` return `note` and `follow_up`.

## [0.50.0] - 2026-12-24

One question a day (M41S2). Schema v26 (`questions`, `notes.question_id`); the database
migrates on the next start, after the automatic backup.

### Added
- *A question for you* on Today, from 17:00: about a note of 1 to 7 days, a campaign
  without a new idea for 30 days, or your view on something. The answer is a private note.
- *Later* brings it back the next day, *Skip* closes it, and both can be undone. Three
  skips in a row make it one a week until you answer one.
- Questions in English and Turkish; one about a note follows the note's language.
- Settings group *Questions*: on or off, hour, language, your own list (one per line).
- An answer about a campaign offers that campaign in *New idea*.
- `/api/questions` and actions `questions.current`, `.answer`, `.skip`, `.later`,
  `.reopen`, for the operator only. No model is involved.

## [0.49.0] - 2026-12-24

Referral links in plain words, a steadier Review, a Chat that ends.

### Added
- *New version* in Review asks what should change ("shorter", "start with a
  question") and changes the current text. Left empty, it writes other wording.
- Review says where each platform of the idea stands (to review, approved, posted,
  no text yet, turned off, not used) and adds a missing one on the spot.
- A referral link without `#ad` is named in plain words: the model is asked to, code
  adds "My referral link is below." when it did not, and Review has a check for it.

### Changed
- Review has the same two rows for every idea: short above, long below. The current
  text is on the left, its update on the right.
- Unticking *Posts carry #ad* on a category also takes `#ad` out of its drafts.
  Approved drafts stay approved, unless referral words had to be added. A post that went out with `#ad` is not reused
  while the rule is off.
- Chat gives up after 90 seconds and shows the seconds while it thinks.

### Fixed
- Chat showed a model's cut-off thinking as its answer. Such a reply is now asked
  for again, and never shown.
- A pasted referral link goes to *Referral links* also when no category has `#ad`.

## [0.48.0] - 2026-12-24

Notes (M41S1). Schema v25 (`notes`, `ideas.source_note_id`); the database migrates
on the next start, after the automatic backup.

### Added
- *Library → Notes*: a thought, kept exactly as typed, that can become an idea later
  with *Make an idea*. Edit, drop and restore it, or delete a dropped one for good.
- *Keep as note* in the quick box, *New note* in the command box.
- An idea's page shows the note it came from. Undoing the idea opens the note again.
- `/api/notes` and its routes, `source_note_id` in `POST /api/ideas`; actions
  `notes.list`, `.add`, `.edit`, `.drop`, `.restore`.
- Permission class `private`, for the operator only: no agent, MCP client or Chat may
  run a note action. No model is asked and no event or log holds a note's text.

### Fixed
- Tests no longer see the shell's OpenAI key, which hid a failing test from everyone
  but CI.

## [0.47.0] - 2026-12-24

Setup in one place (M40S3), which closes M40 and the UX plan.

### Added
- Each platform card holds its own settings: posts a day, the way it posts, notes
  for the model. Saved at once, with undo.
- *Categories* is a tab of Setup.
- Settings: a search over all of them, one Save bar that names the changes, keeps
  them while you look at another tab and can discard them. A reset can be undone.
- `PUT /api/connections/{platform}/settings`; `GET /api/connections` rows carry
  `settings`, `GET /api/settings` rows carry `place`.

### Changed
- Settings show about a dozen everyday ones; the others are under *Advanced*.
- *Model rewrites* is called *AI writing*, *Engagement check interval* is *Check
  replies and numbers every*. Keys and saved values are the same.

### Fixed
- An idea's page kept saying "No drafts yet" when its drafts were finished while
  you were still in a text field.

## [0.46.0] - 2026-12-24

The Inbox empties itself; History and Results replace Timeline and Stats
(M40S2). Schema v24 (`muted_senders`).

### Added
- Inbox: opening a line marks it read; filters *Everything*, *Replies to my
  posts*, *Mentions*, each with its count; *Not interested* hides a sender on
  that platform, with undo and a list to bring them back.
- A reply in the left panel opens at that item.
- *Results*: the best posts, then reactions per post by platform and by idea.
- `GET /api/history`, `GET /api/results`, `POST /api/inbox/senders`;
  `GET /api/inbox?show=`. Events `inbox.sender_hidden`, `inbox.sender_shown`.

### Changed
- Unread items older than 14 days no longer count as new: in the badge, the left
  panel and the quests.
- *Mark all read* covers what the filters show, and can be undone.
- *Timeline* is *History*: plain words, a day at a time, many of a kind on one
  line, technical events only on request. The forecast is in *Week* and on Today.
- *Stats* is under *Results → Details*. The old addresses still open the pages.
- `POST /api/inbox/read` also answers the `ids` it changed.

### Fixed
- A set time could slip by a minute when a post had gone out exactly 24 hours
  before it on a platform at its daily limit.
- The Calendar's arrows no longer ask for a week outside the range when pressed
  again while it is loading.

### Removed
- `GET /api/timeline`: use `/api/history` and `/api/forecast`.

## [0.45.0] - 2026-12-23

The Calendar's week, with movable posts (M40S1). Schema v23 (`contents.pinned_at`).

### Added
- *Calendar* opens on *Week*: a column per day, a row per posting window. Drag a
  post to another window, or open it and write a time. Undo takes it back.
- A set time is kept ahead of the rhythm and the posting windows. Daily limits,
  gaps, halts and sign-in still hold, and room is kept free for it. Missed by two
  hours, it lapses.
- Approved texts that wait are listed below the week and in empty windows.
- `GET /api/calendar`, `POST /api/contents/{id}/time`; actions `drafts.set_time`
  and `drafts.clear_time` (the operator, and Chat after a confirmation).

### Changed
- The forecast steps to the minute of a set time.
- Schedule rows carry `pinned_at` and `pin`.

## [0.44.2] - 2026-12-23

### Fixed
- The Brand Ledger no longer shows each brand twice when it is refreshed while
  it is still loading.

## [0.44.1] - 2026-12-23

### Changed
- Chat's proposal cards say in plain words what would change, with the names of
  the ideas, campaign, category or setting and, for a setting, its value now.
  Code writes these words (`chat/wording.py`); the model's reason is marked as
  *Chat's reason*. The action and its input are folded under *Technical details*.
- `GET /api/chat/proposals` and `POST /api/chat` carry `says` on each proposal.

## [0.44.0] - 2026-12-23

The command box and the chat drawer (M39S2). This completes M39. No schema
change, no new route.

### Added
- `Cmd K` (macOS) or `Ctrl K`, or *Find* in the left panel, finds pages (their
  earlier names too), campaigns, platforms, commands and settings. Commands
  press the existing buttons, so they ask and undo the same way.
- A setting has an address: `#settings/<key>`.
- Undo after turning a platform off.

### Changed
- Chat is a drawer beside any page (*Chat* in the left panel, or `c`) instead of
  a tab on Today. *Enter* sends. A confirmed proposal refreshes the page beside
  it. `#chat` still opens it.

### Fixed
- *All drafts* no longer shows the rows of two lists when a filter is applied while
  the page is still loading.

## [0.43.0] - 2026-12-23

The quick box (M39S1). No schema change.

### Added
- *New idea* opens as one text field. Link, hashtags, brands, category and
  platforms are read from the text, in code, and shown before you add it. It
  offers to join a campaign on the same thing. *More* unfolds the full form.
- A new idea's drafts are written in the background, unapproved. *Needs you* says
  when that failed for good.
- `POST /api/ideas/read`, `POST /api/ideas/{id}/write`, `join_ideas` in
  `POST /api/ideas`; `background.writing` in `GET /api/rail`.

### Changed
- The quick box adds an idea and leaves you on the page you are on, with Undo.

## [0.42.0] - 2026-12-23

The Library: one row per campaign (M38S2). This completes M38. No schema change.

### Added
- A campaign, or an idea on its own, opens as a page with *Text*, *Drafts*,
  *Schedule* and *Results*, at its own address (`#ideas/<id>`).
- Rows show category, rhythm, next and last post. Tick several to change
  category, rhythm or platforms, or to pause, resume or archive them.
- `POST /api/ideas/bulk` with `/undo`; action `ideas.change`.
- A category filter; the search also finds an import batch.

### Changed
- One row per campaign instead of one per idea; paused ones come last.
- Filters work while typing; *Apply filters* and *Refresh* are gone from Ideas.
- Adding or removing a platform on a row can be undone, approvals included.
- *Contents* is called *All drafts*. The API keeps its name.
- The offers to join ideas are folded into one line.

### Fixed
- The undo note appears before the list refreshes, so a quick `z` finds it.

## [0.41.0] - 2026-12-23

Campaigns: texts on one topic take turns (M38S1). Schema v22 (`campaigns`,
`ideas.campaign_id`); the database migrates on the next start, after the
automatic backup. Nothing is joined by itself.

### Added
- Library → Ideas offers to join ideas that share a topic. The texts of a
  campaign alternate on each platform. *Join*, *Not now* and *Leave campaign*
  can be undone.
- `GET /api/campaigns` and its routes; actions `campaigns.list`, `.join`,
  `.leave`; a card on Today while topics could be joined.

### Changed
- A recurring topic waits about a day before it posts on its next platform.
  Before, one idea could go out on several platforms within the hour. One-shot
  ideas, posts near their longest gap and *Publish now* are not held.

## [0.40.0] - 2026-12-23

One mode switch, and undo instead of asking (M37S2). This completes M37. No
schema change.

### Added
- *Off · Rehearsal · Live* at the top of Today. *Live* names the first post
  before it switches, and says when publishing is off or safe mode is on.
- Undo notes, by button or `z`, for pausing, resuming, archiving and approving.
- **Pause** on each of the next posts on Today.
- `GET /api/today?fresh=true`; `publish_enabled` in `GET /api/rail`.

### Changed
- Scheduler and Settings show the mode and link to Today; their own switches
  are gone. A click on the mode in the left panel opens Today.
- *Archive idea* happens at once, with Undo.

## [0.39.0] - 2026-12-23

Five pages and Today (M37S1). No schema change.

### Added
- **Today**, the page the dashboard opens on: what needs you, the next posts,
  what went out in the last 24 hours. One cause makes one card: 17 alerts about
  missing texts are now "16 ideas to review".
- Every tab has an address: Back, Forward, reload and bookmarks work.
- *New idea* in the left panel, from any page. A platform icon opens its card.
- `GET /api/today`; `needs`, `next_posts`, `replies` and `quiet_until` in
  `GET /api/rail`.

### Changed
- The menu has five entries: Today, Library, Calendar, Inbox, Setup. The old
  pages are their tabs, under the same names.
- The left panel shows what needs you, what posts next, the platforms and new
  replies. The counts are under Stats, events and problems under Timeline.
- `dry` mode reads *Rehearsal*, in yellow: nothing is posted.

## [0.38.0] - 2026-12-23

One refreshed text shortly before an idea returns (M36S3), which completes M36.
Schema v21 (`contents.refreshes`); the database migrates on the next start,
after the automatic backup. Existing drafts are not changed.

### Added
- Four days before a recurring idea returns, the model writes one refreshed
  text for the platforms where it returns. It waits in Review and never posts
  unread. Setting *Refresh before a return* (days; 0 turns it off).
- Review shows the text that went out next to the new one, with the changed
  words marked. `k` keeps the old text; undo takes that back.
- Action `refresh.status`; `keep` in `review.decide`, `kept` in `review.undo`.

### Changed
- A text that already went out on a platform waits 60 days before it may go out
  there again, and never repeats on X, also when it was approved by hand.
- No bulk or automatic approval takes a refresh.
- *Rewrite reserve* is 0 unless you set it: the refresh takes its place.
- In Review `j` goes to the next text and starts over at the end; `k` no longer
  goes back.

## [0.37.1] - 2026-12-23

### Fixed
- A new text may tag only accounts the operator named: in the idea's text,
  topic or mentions, or in the rewrite notes for the platform. A text that tags
  another one is sent back to the model twice, then refused; the old draft
  stays. Before, the model could sign a post with the operator's own handle,
  which counts as an official one.
- Earlier posts are shown to the model without their links: it turned the end
  of `linktr.ee/name` into `@name`.

## [0.37.0] - 2026-12-23

Two texts per idea instead of one per platform (M36S2). Schema v20 (`texts`,
`contents.text_id`); the database migrates on the next start, after the
automatic backup. Existing drafts are not changed.

### Added
- New drafts share a text: a short one for Mastodon, X, Threads, Bluesky,
  Farcaster, Nostr and Lens, a long one for LinkedIn and Facebook. Code adds
  each platform's handle or hashtag, tags and link. A platform added later
  gets the current text without a model call.
- Review shows one card per text. The icons show the exact post for each
  platform; one platform can be edited or dropped alone.
- *Write shared texts* on ideas with older, separate drafts: at most two texts
  take their place, also on platforms that had no draft. It can be undone.
- Routes `POST /api/texts/write`, `PUT /api/texts`, `POST /api/review/restore`.

### Changed
- *Nearly the same as an earlier text* compares only with posts that went out
  and texts that wait, not with drafts you rejected or replaced.
- Redrafting after an edit of the idea writes one text per size.
- The model may not add facts or speak for a brand, and has more room to
  think: many failed drafts were replies cut off at 400 tokens.
- A shared text that is too long for a platform is refused with the platform's
  name, never cut.

### Fixed
- Undoing two text changes in a row brings back both.

## [0.36.0] - 2026-12-22

Review one idea at a time, with undo (M36S1). No schema change.

### Added
- The Review page shows one idea with the newest draft of every platform side
  by side. Passing drafts start as *Will be approved*; `1`–`9` drops one,
  `Enter` takes the step and opens the next idea, `e` edits in place, `r`
  writes a new version, `←`/`→` go to another idea.
- `z` (or *Undo*) takes back the last step, edit or new version, as often as
  needed. A draft that is posting or posted stays as it is.
- Actions `review.steps` (read), `review.decide` and `review.undo` (approve);
  routes `GET /api/review/ideas`, `POST /api/review/decide`,
  `POST /api/review/undo`, `POST /api/contents/{id}/restore`.

### Changed
- Review asks only what is needed: no second text for a platform that already
  has an approved one waiting, and none for a platform that is off (the page
  names those). Older versions and passed checks are under *Details*.
- A draft with a failed check, or an image without alt text, is never approved
  by `Enter` unless you pick *Approve anyway* on it.
- Ideas with a failed check come first, then the ones due soonest.
- The Review number in the left panel counts ideas, not drafts.
- Auto-approve and trusted scopes moved below the review.

### Fixed
- A redraft for which the model gives no usable text answers 502 with a plain
  reason instead of an internal error; the draft is unchanged.

### Removed
- *Approve latest drafts* on the Ideas page: it approved text nobody had
  opened. *Review* takes its place; the route stays.

## [0.35.0] - 2026-12-22

Frequency is set where an idea is written (M35). Schema v19 (`categories`,
`ideas.own_frequency`); the database migrates on the next start, after the
automatic backup, and no idea's frequency changes.

### Added
- Categories (*Own work*, *Referral links*, *One-shots*, and your own) hold a
  frequency, platforms, hashtags and the `#ad` rule. An idea follows its
  category or has its own frequency.
- New idea and Edit idea share one *Category* and *Repeats* row, in days and
  weeks instead of hours. New idea also takes the link, hashtags and an image.
- Edit idea changes the link, hashtags, category, frequency, platforms and
  image as well as the text.
- A warning when a platform is asked for more regular posts a week than its
  daily limit allows; Settings → Categories shows the table and a proposal.
- Actions `categories.list` (read) and `categories.set` (settings);
  `ideas.create` takes `category`. Routes under `/api/categories`.

### Changed
- A frequency slower than about two weeks sets the longest gap to two weeks
  more than itself, so a post every 4 or 8 weeks is not called overdue at once.
- Imported ideas follow their category.

### Removed
- The Interval policy card and the *Make recurring* button. Their routes stay.

## [0.34.1] - 2026-12-22

### Fixed
- `#ad` goes on referral posts (`RefLink`), as the MVP plan asked, and no
  longer on the operator's own projects (`SelfPromotion`). It was the other way
  round since v0.15.0.
- Mastodon drafts keep their words whole: the text was split at 200 characters
  and joined with a space, which broke the word there.

## [0.34.0] - 2026-12-22

A switch per platform, and fixes from the first setup round.

### Added
- Each Platforms card has an on/off switch (`POST /api/connections/{platform}/switch`),
  the same setting as "Platforms allowed to publish". A platform that is off
  raises no alerts or problems and gets no reserve rewrites. Before, the
  reserve also wrote variants for platforms that could not publish.

### Fixed
- A reply that is the model's reasoning, or cut off, is no longer taken for a
  post: it is asked for again, up to three times. The gateway's `auto` routing
  sometimes picks such a model; this was behind the over-long Farcaster drafts.
- The model is told how much room the link, hashtags and mentions leave, in
  characters and words, and gets two shortening retries that each ask for
  less. Farcaster drafts are measured in bytes, as Farcaster counts them.
- "Problems in 24 h" drops a failed reserve rewrite once its retry is written,
  and hovering a clipped row shows its whole text.

### Changed
- Timeline rows show the platform's icon instead of its name.
- The Ideas legend is one compact line of real platform marks.
- The interval policy card moved from Ideas to Settings and offers ideas by
  topic.

## [0.33.2] - 2026-12-22

Lens signing and Threads setup explain themselves in the Connect dialog.

### Fixed
- Signing in a browser wallet (Lens, Farcaster) connects the wallet to the page
  first, which wallets require, and says so when another account is selected.
- A platform card shows the reason an API check was refused, not only "the API
  refused the credentials".
- Connect Lens checks at once whether the new sign-in can post and says why
  not. The default Lens app sponsors no posts, which the docs had wrong.
- With no wallet extension in the browser, the dialog says no request will
  come and how to sign elsewhere, with a Copy message button.

### Added
- Every installed wallet extension gets its own sign button (EIP-6963).
- Connect Threads carries the Meta app steps with links and the `.env` lines;
  it opens by itself while the app id or secret is missing.
- `connect.status` rows list `unset`: the `.env` settings the flow still needs.

## [0.33.1] - 2026-12-22

Connect dialog fixes from the first full setup round.

### Fixed
- Connect Mastodon takes your handle (`@you@mastodon.social`) or profile
  address as well as the server name.
- Connect Bluesky finishes by itself: the dialog sees the callback page
  complete the login and shows the account, instead of asking for a code. A
  refusal on that page shows in the dialog too.
- Connect Lens lists the wallet's accounts to pick from when it has several,
  instead of stopping with an error.

### Changed
- Each Connect dialog input with a set format shows an example below it.
- New read action `connect.flow` (`GET /api/connect/flow/{flow_id}`).
  `connect.start` for Lens answers `choose_account` when the wallet has
  several accounts and none was named.

## [0.33.0] - 2026-12-20

Closes every item of `AUDIT_2026-12-20_v3.0.md` (35 items). Schema v18
(`ideas.origin`, an index on `contents.auto_approved_at`); the database
migrates on the next start, after the automatic backup.

### Fixed
- Bluesky no longer loses its login when a nonce refresh and a token renewal
  overlap; token renewal is locked across processes (app, CLI, MCP).
- Auto-approve: drafts of an agent's idea stay in the agent's scope;
  turning a scope off can no longer be undone by a concurrent save;
  auto-approved drafts no longer count toward their own scope's trust; the
  link check compares exact links, bare domains included, and `nostr:`
  references always wait for you.
- Bulk approval (scope and "approve passing") leaves drafts with an image
  for a look and no longer stops halfway on an error.
- A card confirmed twice runs its action once. A stale rewrite-hint card no
  longer overwrites hints you edited, and a dismissed one stays closed.
- Removing or swapping an idea's image lists the approved drafts that still
  carry the old one and offers to unapprove them; each draft shows its own
  image and alt text. A missing image file holds the draft instead of
  halting the platform. Opaque PNG screenshots post full size as JPEG;
  16-bit PNGs no longer post white.
- A platform error while connecting shows its reason instead of a 500.
  NIP-46 moves to the next relay when one refuses. Threads checks the OAuth
  `state`.

### Changed
- Removing a platform also deletes its stored API credentials (new action
  `connect.forget`); `.env` credentials stay and the dialog says so.
- Agents and chat can no longer attach an image by file path (send
  `data_base64`), draft AI alt text, or mark alt text as AI-written.
- Chat can no longer propose the publishing switches or `confidence_*`
  settings, `brands.add` (now its own `brands` class) or other cards'
  `suggestions.*`. Refused agent and chat attempts are recorded as
  `action.refused`.
- `events_days` must be at least `confidence_delegated_days`.
- Retention also deletes unused images (after 7 days) and old chat cards.
- Image uploads over the size cap are refused before the body is read.

## [0.32.0] - 2026-12-20

### Added
- Images post on Threads and, through Buffer, on X, LinkedIn and Facebook
  Pages (M34S2; closes M34 and the images plan). Threads creates an image
  post from the Blossom-hosted URL with your alt text. Buffer first copies
  the hosted image into its own storage (your Buffer API key needs the
  `assets:write` and `assets:read` scopes), then posts with it attached;
  Buffer has no alt-text field, so alt text does not reach X, LinkedIn or
  Facebook. As everywhere, a failure before the post posts nothing.

### Changed
- Every platform can now post a draft's image on its API route. X,
  LinkedIn and Facebook on the browser route stay held with "images post
  only through <platform>'s API".

## [0.31.0] - 2026-12-20

### Added
- Images post on Nostr and Farcaster through Blossom (M34S1). Images are
  hosted on a public Blossom server (new setting `blossom_server`, default
  `https://blossom.primal.net`) with uploads signed by your Nostr key or
  connected signer app. Nostr notes carry the image URL and an `imeta` tag
  with its alt text; Farcaster casts carry it as an embed (Farcaster has no
  alt text). A failed upload posts nothing. Hosted images are public and stay
  on the server after a post is deleted.

### Changed
- Without a Blossom server or a Nostr key, drafts with an image on Nostr or
  Farcaster are held with the reason.

## [0.30.0] - 2026-12-20

### Added
- Images post on Mastodon, Bluesky and Lens (M33S1; closes M33). The publish
  path hands the draft's stored image and its approved alt text to the
  client, which fits it to the platform's limits and uploads it before the
  post: Mastodon with `POST /api/v2/media` (limits read from the instance,
  alt text as the description), Bluesky as an `uploadBlob` embedded with alt
  text and aspect ratio, Lens on Grove named in image metadata with its
  `altTag`. An upload that fails posts nothing and records `failed`, so the
  scheduler retries it; a post never goes out without its image.

### Changed
- The image hold lifts on Mastodon, Bluesky and Lens when they post through
  their API. On the browser route a draft with an image is held with "images
  post only through <platform>'s API"; Threads, Farcaster, Nostr and the
  Buffer platforms stay held until M34.

## [0.29.0] - 2026-12-20

### Added
- Images in the dashboard (M32S2; closes M32). An idea's detail row has an
  Image section: attach a JPEG, PNG or WebP (location and camera data are
  removed before it is stored), see the preview, write its alt text, or
  remove it. Each draft card says whether it carries the idea's image. A
  Review card whose draft carries an image shows the thumbnail and the
  alt-text editor next to the `image` check; "Draft alt text with AI"
  appears only when an alt-text model is set, and its proposal is saved only
  when you save it. Drafts with an image still do not post until M33 and
  M34 add the upload routes.

## [0.28.0] - 2026-12-20

### Added
- Images, part one (M32S1; plan `plans/2026-12-20_IMAGES_PLAN.md`). Attach
  one JPEG, PNG or WebP to an idea (`media.attach` by path or base64,
  `POST /api/ideas/{id}/media`); the file is stored by hash beside the
  database with EXIF, GPS and other metadata stripped. Drafts written
  afterwards carry the image; attaching or detaching never changes drafts
  already written. A draft with an image gets the review check `image` and
  cannot be approved, singly or in bulk, until the image has alt text;
  approval copies the alt text into the draft, so later edits do not change
  what was approved. Alt text is the operator's (`media.set_alt`,
  `PUT /api/media/{id}/alt`), or proposed by a vision model when the new
  setting `freellmapi_vision_model` is set (`media.draft_alt`, never saved by
  itself). `media/fit.py` brings an image within a platform's byte and edge
  limits (used by the upload routes in M33 and M34).
- Until a platform's upload route ships, a draft with an image is held in
  the schedule and refused by the publish preflight ("images are not yet
  supported on <platform>"); nothing posts without its image. Auto-approve
  never takes a draft with an image.

### Changed
- Schema v17: a `media` table, `ideas.media_id`, `contents.media_id` and
  `contents.media_alt`. New dependency: Pillow.
- AI policy (`AGENTS.md`): alt-text drafts for attached images are permitted.

## [0.27.0] - 2026-12-20

### Added
- Auto-approve, earned and vetoable (M31S2; closes M31). A scope (who asked ×
  platform × idea kind) is offered auto-approve after
  `confidence_delegated_days` (14) at Trusted with no needs_review, no halt and
  engagement not below baseline; only the operator turns it on
  (`confidence.delegate`, `POST /api/confidence/delegate`), and off always
  works. Inside the `confidence` job, at most `confidence_daily_cap` (3)
  passing drafts per scope a day are approved, never for a platform's first
  post, a link or handle new to the ledger, or an edited idea. Each waits
  `confidence_veto_hours` (6): the scheduler view and the publish preflight
  refuse it until then; rejecting it is the veto, approving it yourself
  clears the wait. A rejected or edited auto-approved draft, a needs_review, a
  halt, engagement under baseline or a lost Trusted band switches the scope
  off (`confidence.demoted`, with the reason) and restarts its time at
  Trusted. An Auto-approve card in Review, `confidence.show`,
  `GET /api/confidence`, the rail's `veto_waiting`, and a weekly sample in the
  recap.

### Changed
- Schema v16: `contents.auto_approved_at` and `contents.veto_until`.

## [0.26.0] - 2026-12-20

### Added
- Confidence bands at work (M31S1). Band thresholds are settings
  (`confidence_*`, plan defaults: Familiar at 15 reviews and 80 % approved
  unchanged; Trusted at 30 reviews over 14 days, 90 % unchanged and no
  rejection in the last 10); the scorecard uses them. In Review, drafts of a
  Familiar-or-better scope (who asked × platform × idea kind) whose checks
  pass come first, tagged "likely fine". A bar lists Trusted scopes with
  passing drafts and approves them in one click (`review.approve_scope`,
  `POST /api/review/scopes/approve-passing`; operator only; below Trusted it
  answers `conflict`). A worker job records `confidence.promoted` and
  `confidence.demoted` once per band change. Nothing approves on its own.

## [0.25.0] - 2026-12-20

### Added
- Chat panel (M30S1; closes M30). A Chat view, shown only when AI is on,
  answers questions from Darkwire's own data: the model names read actions and
  code runs them (at most two rounds). A requested change comes back as
  proposal cards, each one typed action and its input; code checks them and
  drops unknown actions, invalid input and anything that would approve a
  draft or connect a platform. A proposal runs only when the operator presses
  Confirm, as the new origin `chat` (`action.run` and drafts record it). Chat
  proposals stay apart from suggestion cards. Routes `/api/chat`,
  `/api/chat/status`, `/api/chat/proposals` (confirm, dismiss); with AI off
  the view is hidden and `/api/chat` answers 503.

## [0.24.0] - 2026-12-20

### Added
- More history, rewrite notes, a posting streak and a weekly recap (M29S3;
  closes M29). Threads (without numbers), Farcaster, Nostr and Lens now read
  the operator's own posts of the last 90 days. A rewrite-note card per
  platform proposes a note from those posts (usual length, hashtag habit,
  whether links do worse); accepting saves it in the new `rewrite_hints`
  setting (one text per platform, `REWRITE_HINTS`), which model rewrites add to
  their prompt; template drafts ignore it. The posting streak counts weeks with
  a publish; weeks in `declared_breaks` (`DECLARED_BREAKS`) or with a halt are
  grace, and there are no reminders. The weekly recap compares last week with
  the operator's own 90-day weekly average and names one suggestion at most.
  New read actions `streak.show` and `recap.show`; a "This week" card on the
  Suggestions page; `show_progress` hides it too.

## [0.23.0] - 2026-12-20

### Added
- Setup progress, quests and a read-only scorecard (M29S2). The Suggestions
  page gains three cards. Setup: per platform, connected → checked → first
  post confirmed → reserve full → runway 14 days, each step saying what it
  unlocks, plus the trust level (observe, draft, rehearse, live) that
  describes the state. Quests: missing drafts (agents work them with
  `drafts.generate`), short reserves and waiting replies, the same list for
  the operator and agents. Scorecard: per origin × platform × idea kind, drafts
  approved unchanged, edited and rejected, the band the record reaches and what
  the next needs; nothing unlocks until M31. New read actions `progress.show`,
  `quests.list`, `scorecard.show`; route `GET /api/progress`; setting
  `show_progress` (`SHOW_PROGRESS`) hides the setup strip and quests.

### Changed
- Every new draft records who asked for it: `operator`, `agent` (an action run
  as the agent) or `reserve` (the reserve job). Schema v15 adds
  `contents.origin`; older drafts stay unknown.

## [0.22.0] - 2026-12-20

### Added
- Suggestions from your own history (M29S1). Darkwire reads your own Mastodon
  and Bluesky posts of the last 90 days with their numbers (read-only, reposts
  skipped; schema v14 stores them in `observed_posts`) and rules, with no AI,
  turn them into cards: posting windows that match when you post and get
  engagement, and handles you mention often that are not in the Brand Ledger.
  Each card shows its evidence and proposes one action; Accept runs exactly
  that action as the operator and records `suggestion.accepted`; Dismiss hides
  it until the data changes. A weekly worker job (`observe`) re-reads each
  platform. New Suggestions tab beside the Inbox, with a count in the rail
  (`suggestions_open`) and a "Read my posts now" button. New actions
  `suggestions.list` (agents may read), `suggestions.accept`,
  `suggestions.dismiss`, `observe.run` and `brands.add` (operator only).

## [0.21.0] - 2026-12-20

### Added
- Connect Threads, Bluesky and Nostr without pasting secrets (M28S2).
  Threads: allow Darkwire on Meta's page and paste the code (needs
  `THREADS_APP_ID`, `THREADS_APP_SECRET`, optional `THREADS_REDIRECT_URI`);
  the 60-day token is stored and kept fresh. Bluesky: approve on Bluesky's own
  page (atproto OAuth with PKCE and DPoP-bound tokens); it redirects to the
  app's `/connect/callback/bluesky`; no app password needed. Nostr: keep the key
  in a signer app (NIP-46 over NIP-44) and connect with a `bunker://` address or
  a QR code; each post is signed by the app. `.env` values still win. New
  dependency `cryptography` (declared).

## [0.20.0] - 2026-12-20

### Added
- Connect without pasting keys (M28S1). Lens: sign Lens's sign-in message in your
  wallet. Farcaster: sign the signer request (EIP-712) in the wallet that holds
  the custody address, then approve the signer in the Farcaster app by QR code.
  Mastodon: authorize Darkwire on your server and paste the code. From the
  Platforms page's new Connect dialog (one click with a browser wallet) or the
  CLI (`do connect.start` / `do connect.finish`, operator only);
  `connect.status` shows what each platform misses. Credentials are stored in
  `runtime/api_tokens/<platform>.json` (0600); an `.env` value still wins. New
  dependency `segno` (QR codes).

## [0.19.0] - 2026-12-20

### Added
- Local MCP server (M27): `autonomedia-mcp` speaks MCP over stdio, started by
  the client on the operator's machine (no network port). One tool per action
  the agent may run (`ideas_list`, `ideas_create`, `drafts_generate`, ...), with
  a JSON Schema each and a read-only hint for reads. Every call runs as the
  agent: approving, connecting and settings are not listed and are refused by
  name. Answers are the `do` envelope as text and structured content. Setup for
  Claude Code: `claude mcp add darkwire -- uv run --directory <checkout>
  autonomedia-mcp`. New dependency `mcp` (official Python SDK).

## [0.18.0] - 2026-12-20

### Added
- Agent surface (M26). `autonomedia-ideas actions` lists typed actions with their
  parameters and permission class; `autonomedia-ideas do <action>` runs one, never
  prompts, and prints one JSON document (`{"ok", "action", "result"}` or
  `{"ok": false, "error": {"code", "message", "hint"}}`) with exit codes 2 invalid,
  3 not found, 4 refused, 5 conflict. `--agent` (or `AUTONOMEDIA_AGENT=1`) runs as
  the agent origin, which may read, draft and suggest but not approve, connect or
  change settings; every action that changes something records `action.run` with
  its origin. First actions: ideas, drafts, queue, stats, alerts, review, reserve,
  brands and settings. Guide: `docs/AGENT_GUIDE.md`; skill file:
  `docs/agent/SKILL.md`.
- `lens-login --external`: sign Lens's sign-in message in your own wallet and paste
  the signature; Darkwire checks it against the address before sending it, and no
  recovery phrase or key is typed. A wallet added as a Lens account manager can
  sign in too.
- `backup_overdue` alert when the newest backup is more than 26 hours old.
- Audit files: `AUDIT_2026-12-19_v1.0.md` and `AUDIT_2026-12-20_v2.0.md`, both fully
  fixed; plan `plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md` (M26–M31).

### Changed
- Publishing never repeats a post that may be live: a draft whose last attempt
  needs review is not picked by the scheduler or the CLI without `--repost`; the
  claim refuses published, needs-review and archived drafts; errors after a post
  was sent end `needs_review` (and halt) instead of `failed`; browser failures
  before the click end `failed` ("nothing was clicked"); idempotency keys are per
  draft. A crashed attempt is parked after 32 minutes (was 10).
- The event loop never waits on SQLite: the scheduler, publish path, sessions,
  engagement and research run their database work in worker threads, and saved
  settings are cached (refreshed every 2 s off the loop). A test guard enforces it.
- A failed database write rolls back instead of being committed by the next
  caller; writes a function forgets to commit are rolled back; migrations are
  atomic; settings and their events save together.
- Schema v11–v13 unify `approved_at` and `last_posted_at` formats and add a
  `post_history` index by platform.
- Security: the dashboard refuses to be framed; research refuses private hosts and
  re-checks redirects; probing routes are POST; `/docs` and binding beyond loopback
  need an explicit opt-in; error details no longer leak internals.
- The code is split into packages (`core/database/`, `scheduler/`, `publish/`,
  `cli/commands/`, frontend modules) with folder READMEs, a generated code
  skeleton (`just skeleton`) and stricter tooling (ruff `B`/`SIM`, mypy over all of
  `src/`).

### Added (since 0.17.0)
- Lens (API-only), through the Lens GraphQL API. `lens-login` signs Lens's sign-in message once
  with the wallet that owns the account (recovery phrase or private key, hidden prompt, never
  stored) and keeps the session in `runtime/api_tokens/lens.json` (0600); the access token is
  renewed with the refresh token, which is replaced on every renewal. A post's text is stored on
  Grove as text-only metadata (Lens metadata 3.0.0), then posted with the account's signless mode;
  a post that would need a wallet signature is refused before anything is sent. Published once
  the transaction is indexed; links open on hey.xyz. Numbers (upvotes, reposts, comments, quotes)
  and the inbox (comments, mentions, quotes) come from the same API. `LENS_APP_ADDRESS` names
  your own Lens app (default: Lens's public app).
- Nostr (API-only: no browser, no company). Notes are NIP-01 events signed with
  `NOSTR_SECRET_KEY` (nsec or hex) and sent to `NOSTR_RELAYS`; published when a relay confirms.
  Hashtags become `t` tags; links open on njump.me. Numbers (reactions, reposts, replies, quotes)
  and the inbox (notes tagging you) are read from the same relays, keeping only events whose
  signature verifies. New dependencies `coincurve` (libsecp256k1) and `websockets`.
- Darkwire also reads the home `~/.env`, for the variable names `.env.example` documents only,
  after the project's `.env`; an app started by the login agent now finds the same keys as one
  started from a terminal.
- Farcaster, posted through Neynar's API (API-only: no browser path). `farcaster-signer` makes
  the signer once: the signing account's recovery phrase is read from a hidden prompt, checked
  against the fid's custody address, used in memory and never stored; Neynar sponsors the
  onchain fee. Casts carry an idempotency key and are cut to 320 bytes; numbers and the inbox
  read likes, recasts, replies, mentions and quotes. New dependency `eth-account`.
- The first engagement read of a platform stores its inbox backlog as read; only later items
  count as unread.
- Engagement and a replies inbox (schema v10). For every platform with API credentials, a
  background `engagement` job reads likes, reposts, replies, quotes and views of recent posts
  (Stats → Engagement) and their replies, mentions and quotes (new **Inbox** page with an unread
  count). Settings → Engagement sets the interval and window; **Check now** reads at once.
  `post_history.external_id` keeps each API post's platform id; tables `post_metrics` and
  `inbox_items`. Darkwire never replies or posts from here.
- A browser-automation caution: a README section ("Use With Caution") and a note on the
  Platforms page stating the account and terms-of-service risks, and that X bans scripting its
  website.
- Threads posts through its own official API (`THREADS_ACCESS_TOKEN`, optional
  `THREADS_APP_SECRET` to exchange a one-hour token); the token is refreshed weekly and kept in
  `runtime/api_tokens/threads.json`.
- X, LinkedIn and Facebook Pages can post through Buffer's API (`BUFFER_API_KEY`;
  Settings → Publishing → *Post through the official API* → "X via Buffer" and so on). Posts are
  shared at once on the platform's Buffer channel and recorded with the network's post link; the
  Platforms card says "posts through Buffer".
- Official-API posting for Mastodon and Bluesky (Settings → Publishing → *Post through the
  official API*). Posts, sign-in checks and read-back use the platform's API instead of a
  browser; credentials live in `.env` (`MASTODON_ACCESS_TOKEN`; `BLUESKY_HANDLE`,
  `BLUESKY_APP_PASSWORD`). Bluesky posts carry link, hashtag and mention facets.
- Hot topics (plan Phase 7): a **Topics** page and `research` job. **Research now** reads the
  enabled free public feeds (Google News for watch terms and ledger brands, Google Trends, Hacker
  News, Reddit, Mastodon trends, Bluesky trending), drops duplicates, and groups the items into
  topics that cite their sources (the model when it is on, shared headline words otherwise).
  Brands and related ideas are matched in code. Runs are archived and browsable; **Use topic**
  opens a prefilled one-shot idea that keeps `source_topic_id`. Research settings group; CLI
  `research run|list|show`; schema v9 (`research_runs`, `research_items`, `topics`,
  `ideas.source_topic_id`); dependencies `httpx`, `defusedxml`.
- Brands carry an operator-editable baseline hashtag. `POST /api/brands` and
  `PATCH /api/brands/{key}` accept `hashtag`; a blank or omitted value derives
  from the display name, and the Brands view adds a Baseline hashtag column with
  an inline editor.

### Changed (since 0.17.0)
- An API platform is green only after a check through its API (`api_checked:<platform>`); a
  browser check from before the switch no longer counts, and an API refusal expires it.
- Tests start with every documented variable unset and restore the environment afterwards, so
  the operator's shell or `.env` can never change a test's outcome.
- README rewritten for Darkwire: what it does, how each platform posts, quick start, daily use,
  safety model; no operator-specific data or stale milestone references. The repository is now
  github.com/bparlan/darkwire.
- The exported posts CSV (`docs/*.csv`) is no longer tracked; operator data stays local.
- A known brand with no handle for a platform now renders its stored baseline
  hashtag (for example `#Kalshi`) instead of `⟨unresolved:<key>⟩`. An unknown
  brand key still renders the unresolved marker, reports a warning and blocks
  publish.
- The Ideas workbench is a dense queue: one expanded detail row at a time with
  base content, cadence, drafts and idea controls; humanized status chips and
  filter labels; a header count fed by `GET /api/ideas/summary`; and keyboard
  navigation (`n` new, `/` search, `j`/`k` move, `Enter` open, `Esc` close).
- The dashboard activates the vendored Gruvbox theme, merges draft coverage and
  warnings into one Drafts cell, and exposes row-level **Approve latest drafts**
  and **Edit draft** actions behind confirmation dialogs. The Contents, Brands,
  Platforms and Scheduler views share the same seven-column table language and
  detail rows; the Scheduler gate strip names the blocking, paused and publishing
  platform.

## [0.17.0] - 2026-12-14

The per-idea repeat policy (M25): each idea carries its own cadence and an
optional repeat window, so campaign content stops while evergreen content keeps
going. Pacing keeps one source of truth in `post_history`.

### Added
- Per-idea repeat policy: `ideas.cooldown_hours` (minimum hours between repeats) and
  `ideas.lifetime_days` (repeat window, empty = evergreen). `POST /api/ideas` accepts both,
  and `POST /api/ideas/{id}/policy` changes them for an existing idea without touching its
  approvals or stored drafts. The window opens at the idea's first published post, so a
  draft waiting for review cannot burn it.
- The rail create form takes a cadence and a window; an Interval Policy card applies both
  to an existing idea; the idea detail row shows `Cadence`; the schedule marks retired
  content with a `retired` chip and the reason `lifetime reached`.
- Preview now stores the first draft for every targeted platform instead of
  returning a dry-run stub. The platform pills in the Ideas table add a target
  and store its draft, while approval stays a separate decision; a failed
  rewrite leaves a retryable target and no empty draft.

### Changed
- A `cooldown_hours` of `0` now means "due on the next tick" instead of silently becoming
  a week. The pool stretch still multiplies the base cadence and clamps it at
  `SCHED_MAX_INTERVAL_DAYS`, so an idea-level value is a floor.
- An opening database self-heals `cooldown_hours` and `lifetime_days` and drops the four
  dead `ideas` counters (`last_posted_at`, `duration_days`, `post_count`,
  `execution_duration`), which stay live on `post_history`.
- The workbench shell moves runtime mode, publish flag, session coverage, review
  and approved counts into the rail nav. The separate status strip is gone, the
  rail footer carries the version, and Platforms lays out two cards per row at
  desktop widths.
- The Ideas table gives status, platform targets and actions their own columns;
  the platform pills are the add-target control.

### Fixed
- Editing a brand handle without a profile URL keeps the stored link instead of
  clearing it.

## [0.16.0] - 2026-12-14

The brand ledger (M24): one registry of brands and their per-platform handles,
rendered into drafts before rewriting, so each platform gets its own audited
@handle and an unresolved token can never reach a publish.

### Added
- `brands` and `brand_handles` tables plus `src/autonomedia/content/brands.py`.
  `{{brand:<key>}}` tokens resolve per platform and case-insensitively;
  an unknown brand or a missing handle renders `⟨unresolved:<key>⟩` and reports
  a warning. Archived brands still resolve so stored text keeps its meaning.
- A Brands view in the rail: one row per brand, one column per connectable
  platform, Set/Edit handle, Rename, Mark checked, Archive/Unarchive, and a
  stale chip driven by `BRAND_STALE_DAYS` (default 90). Only an operator
  re-check writes `checked_at`; nothing scrapes a profile or verifies a URL.
- `/api/brands` CRUD, `/coverage`, `/tokens` for the operator picker, and
  `/api/contents/{idea}/{platform}/rerender` plus `/variants`. Re-rendering
  appends a new unapproved `contents` row; every earlier `spec_id` stays
  listed read-only from the Contents surface.
- Contents rows show `chars/limit` and unresolved warnings; publish preflight
  refuses an approved body containing an unresolved token with a 409 naming
  the platform and token.
- `scripts/db/import_mention_registry.py` promotes the legacy mention registry
  once and is idempotent: `twitter` folds onto `x` (the `x` value wins), and a
  second run reports `imported=0 handles=0`.

### Removed
- `content/transforms/entity_normalizer.py` and its test. Free-text
  auto-detection no longer rewrites handles; only explicit tokens do.

## [0.15.0] - 2026-12-13

Paced publishing and the operator surface (M21-M23): approved drafts now move
through one queue with repeat intervals, platform caps and gaps, while the rail
shows when each draft will run and why it is blocked.

### Added
- `src/autonomedia/scheduler.py`: one content per tick, selected from approved
  and unpaused rows. Repeat intervals back off 19.6, 39.2, 78.4, 112 and 112
  days; per-platform daily caps, platform gaps, a global gap and a 72-hour
  same-link window all read the same snapshot the rail displays.
- `GET /api/schedule`, `GET /api/schedule/next`, `autonomedia-ideas schedule
  [--json]`, and a schedule view in the rail with each row's next due time and
  blocking reason.
- `POST /api/schedule/mode` and `POST /api/schedule/halt` back the rail's
  Off / Dry run / Live switch and Halt now button. The rail's mode is a
  persisted operator override that a running loop reads on its next tick, and
  the panel names the source and the live-enabled platforms.
- A global halt with `autonomedia-ideas halt`, `halt --clear`,
  `POST /api/schedule/clear-halt`, and a global banner. Halt blocks the
  scheduler but not an explicit operator publish.
- `autonomedia-ideas run --mode off|dry|live` and `pause`/`resume` by content,
  idea or platform.
- Six-platform publish verification: per-platform permalink recognition for
  Mastodon, X, Bluesky, Threads, LinkedIn and Facebook Pages. The single click
  site stays in `publish.py`; handlers still never locate a submit control.
- Rail content cards show status, spec, provider/model, next due time and last
  URL, with bulk approve per idea. Approval never extends to an edited row.
- Ideas rows show all six brand-logo checkboxes. Targeted, approved platforms
  are green; targeted drafts stay red until approved; untargeted platforms stay
  visible but dimmed and disabled, so every idea reads against the same row.
  Checking one approves that platform's newest draft and clears its pause;
  unchecking revokes every approval for the idea/platform pair. Invalid
  platforms return `422`, a missing draft or idea returns `409`/`404`, so an
  operator can generate drafts and retry.
- The Create and Preview forms use the same six-platform checkbox picker
  instead of a comma-separated text field; Preview leaves everything unchecked
  to render all platforms. Each picker has Select all / Clear buttons and a
  live selected count, so the checked state is readable without scrolling.
- The scheduler table shows the exact approved body, a platform icon, and
  ready/blocked counts alongside the existing due time and blocked reason.
- `POST /api/ideas/{id}/platforms/{platform}/publish` exposes the same toggle,
  and the content editor now keeps its Save button visible.

### Changed
- Publishing is content-targeted: `POST /api/contents/{content_id}/publish`
  claims the stored row and records the attempt against it. The old idea-level
  publish path is gone.
- `PUBLISH_PLATFORMS` is a real per-platform enablement switch over all six
  handlers. It defaults to `mastodon`; enable another platform only after one
  supervised real post proves its composer and permalink. `PUBLISH_ENABLED`
  remains the global kill switch and defaults to false.
- Scheduler eligibility and manual publish share the same gates: approved,
  unpaused draft, green session, enabled platform, repeat interval, caps and
  link window. Manual publish bypasses only the scheduler halt and repeat gap.
- Publish history is the single record of an attempt; a successful publish no
  longer writes the legacy `posted` idea status.

### Removed
- The scheduler no longer runs a compose loop and no longer writes
  `scheduled_at`; composition is an explicit preview action.

## [0.14.0] - 2026-12-13

Backlog import and per-draft approval (M20): an exported idea CSV becomes local
ideas with one draft row per idea/platform, and each stored draft is approved,
paused or resumed on its own.

### Added
- `src/autonomedia/ingestion/csv_import.py` + `autonomedia-ideas import`. Rows
  keep their exported id (blank ids get a deterministic `csv-<hash>`), the
  platform set is derived from the exported type (RefLink: `mastodon`, `x`,
  `bluesky`, `threads`; SelfPromotion: all six), the first URL becomes
  `link_url`, hashtags/mentions are copied, and rows with an empty body are
  skipped. `--batch` and `--dry-run` control the batch id and writes.
- `src/autonomedia/content/generate.py` + `autonomedia-ideas generate`. Writes
  only missing idea/platform rows, so reruns are no-ops; a platform failure
  parks the idea as `needs_review` and keeps earlier successes.
- `contents.approved_at` and `contents.paused_at`, exposed by
  `POST /api/contents/{content_id}/approve|pause|resume`. One row is approved
  at a time; pause requires an approval, resume clears only the pause.
- Sensitive-content classification on import: posts mentioning war, graphic
  violence or similar land in `needs_review` until the operator clears them.

### Changed
- Saving a new edit clears every approval for that idea/platform: the operator
  approved the text that was stored, not the next one.
- `contents.id` is a UUID string path parameter; the approve/pause/resume
  routes take it as such.
- `store_idea` and the importer share the same derived-field rules.

## [0.13.0] - 2026-12-12

Agentic draft rewrite: the first draft for an idea/platform is written by a
local model once, formatted by the platform's rules, and stored; the scheduler
and the preview keep reading that same row.

### Added
- `POST /api/ideas/{id}/compose/{platform}`: a dry run of one draft in the
  platform's real post box. It reuses the scheduler's `compose_platform` (so the
  draft is typed exactly once), then returns the recorded text, the read-back
  and an evidence screenshot served by
  `GET /api/ideas/{id}/compose/{platform}/evidence.png`. Nothing is submitted.
- `Composer check` on the Contents page renders that attempt side by side with
  the draft; the Contents view now loads its rows when the operator opens it.
- `src/autonomedia/ai/freellmapi/`: OpenAI-compatible client for the FreeLLMAPI
  gateway. One chat completion per idea/platform at first render, with the
  platform's character limit and title rule in the prompt; the resolved model
  name is stored for audit.
- `AUTONOMEDIA_LLM` kill switch (`off` renders the idea verbatim) and
  `FREELLMAPI_BASE_URL`, `FREELLMAPI_API_KEY`, `FREELLMAPI_MODEL` (default
  `auto`), `FREELLMAPI_REASONING_EFFORT` settings.
- `content.render.draft_limit()`: the per-platform body limit, read from the
  platform handler so the prompt cannot drift from the formatter.
- `POST /api/ideas/{id}/preview` results now carry `provider` and `model`
  beside the exact rewrite the composer will receive.
- `GET /api/connections/health` and `autonomedia-ideas health` (`just health`):
  a read-only liveness check for the connected profiles. Each platform with a
  session gets that profile launched headless (four in parallel) and one
  authenticated-only endpoint is read with its own cookies: `200` is `live`, a
  login redirect is `needs refresh`, a blocked probe is `unknown`. Bluesky and
  X read their signed-in shell instead (IndexedDB session, headless bot wall).
  Platforms without a session are reported without launching anything.

### Changed
- `content.drafts.ensure_draft` is async and calls the model on first use
  instead of only rendering the saved text; the stored row is never rewritten.
  `scheduler.compose_platform` and the preview router await it.
- Stored drafts carry `provider='freellmapi'` plus the gateway's resolved model,
  or `provider='template'`, `model='v1'` when the model is off.
- `tests/conftest.py` forces `AUTONOMEDIA_LLM=off` so the suite never reaches a
  live gateway.
- `threads`, `bluesky` and `facebook_pages` are connectable: `core.config`
  declares their sign-in URL, handle field and proving cookie (Bluesky instead
  proves the login by the signed-in shell bsky.app renders), `connect` accepts
  them, and the Platforms page shows all six as operable cards instead of
  dashed planned ones. The compose plane is unchanged: these three have no
  handler.

## [0.12.0] - 2026-12-12

Bounded Mastodon publish (M19): an operator-triggered `Publish now` path that
clicks exactly one control, proves the result, and stops. The scheduler and the
platform handlers remain compose-only.

### Added
- `ideas.approved_at`: the publish gate. `POST /api/ideas/{id}/approve` sets it;
  only `ready_to_post` + `approved_at` can be claimed for publish.
- `src/autonomedia/publish/`: `check_publish_ready` (disabled 409, missing 404,
  conflict 409, rate window 429), atomic `claim_idea_for_publish`, an attempt
  row before the browser launches, one click, permalink -> timeline fallback.
- `POST /api/ideas/{id}/publish` -> `202 {status: "publishing"}`; the run
  happens after the response. Kill switch `PUBLISH_ENABLED=false` by default;
  `PUBLISH_MIN_INTERVAL_SECONDS=30`.
- New idea statuses wired end to end: `publishing`, `published`,
  `needs_review`, `needs_auth`. Published attempts store URL, observed text and
  a screenshot under `storage/screenshots/`.
- Partial unique index `ux_post_history_published` rejects a second published
  row for one idea/platform.
- Dashboard: per-platform `publish <platform>` button, the latest attempt note,
  and status polling while a publish is in flight.
- Dashboard Platforms page: per platform a live session line (state, account,
  verified-at, profile path) plus `Connect`, `Refresh` and `Remove`. The left
  rail carries the title and a global connection summary instead of a static
  "Connected" badge.
- `POST /api/connections/{platform}/connect` (headed operator login, waits for
  the platform's own session), `POST /api/connections/{platform}/refresh`
  (re-derive and persist status) and `DELETE /api/connections/{platform}`
  (requires `confirm=true`).
- `revoke(platform, profile_dir)` accepts the recorded profile path so Remove
  wipes exactly what the dashboard shows.

### Changed
- `INV-1` narrows from "no publish path" to "no autonomous publish": nothing
  posts on a timer, and the only publish click lives in `publish.py`.
- Publish never touches `attempt_count` or `MAX_ATTEMPTS`, so an ambiguous
  publish cannot consume the compose retry budget.

### Fixed
- Compose records `composed` (or `failed`) and leaves the idea status unchanged;
  it no longer writes the publish-only `posted` status. The scheduler skips a
  draft it already composed, so the 60-second loop no longer retypes it.
- A legacy `post_history` table with the old table-level `UNIQUE` is now given
  the evidence columns before the table is rebuilt, so upgrading an existing
  database no longer fails with `no such column: observed_text`.

## [0.11.0] - 2026-12-12

Session plane, contents matrix, deterministic drafts and an operator rail.
Everything below is local: no new network call, no new service.

### Added
- `connections` table (`platform` PK, `profile_path`, `status`, `last_check`)
  replaces `platform_health`; `<profile>/session.json` stores
  `{platform, handle, verified_at, fingerprint, last_check}` with no secret.
- `connection_status()`: `green` (< 24 h and handle present) / `expired` /
  `uninitialized` / `unknown`, derived from the file and profile dir only.
- `autonomedia connect <platform>` waits for the operator to sign in and writes
  `session.json`; `autonomedia revoke <platform>` confirms, deletes the profile
  and returns the platform to `uninitialized`. One persistent context per
  profile with a deterministic fingerprint; no per-launch UA/viewport
  randomization.
- `contents` table: one draft per (idea, platform, spec id). An operator edit
  appends a new spec row instead of overwriting history.
- Deterministic renderer (`content/render.py`) with `provider='template'`,
  `model='v1'`; `post_history.content_id` links attempts to drafts.
- API: `GET /api/connections`, `GET /api/contents`, `PUT /api/contents/{idea}/{platform}`.
- Dashboard rail: 240 px, `--radius: 0` everywhere, version line, connection
  roster with status dots, `db`/`runtime`/`tests`/`src` indicators, Contents view.
- `scripts/checks/scope_gate.py`: git-native allowlist gate used by
  `just graph-scope-check` (renames and untracked files included).

### Changed
- `/api/health` now returns `{version, increment, db, runtime, tests, src}`;
  a failing section degrades to `unknown` and never returns 500.
- Scheduler composes only verified platforms with a green connection and records
  the attempt in `post_history`; idea status is still never changed.
- `run_manual.compose_one_shot` delegates to `scheduler.compose_platform`, so
  there is exactly one compose implementation.
- `post_history` is append-only: the `UNIQUE(idea_id, platform)` constraint is
  dropped and existing rows are preserved.

### Removed
- `platform_health` table and its helpers, `platforms.is_paused`, the 30 s
  health badge grid, and the duplicate `api/` package (archived under
  `_archive/legacy/`).
- `ai/rewrites.deterministic_rewrite` call in the manual compose path: drafts
  come from the contents matrix, not from a second rewrite pipeline.

## [0.10.0] - 2026-12-12

Redesign round: the runtime is now compose-only. There is no code path that
submits content to any platform.

### Added
- `PlatformHandler.compose()`: opens the platform composer, types the draft at
  human speed (45–140 ms per key, 150–600 ms at word boundaries), and stops.
- `ProfileMissing`: composing refuses to launch a browser when the persistent
  profile directory is absent or empty.
- `autonomedia.__version__` is the single source of truth; `pyproject.toml`
  resolves it dynamically and `/api/health` reports it.

### Changed
- `validate_auth()` reports local profile evidence only: no browser launch, no
  network probe, no cookie decryption.
- Scheduler and manual runner call `compose`; they no longer write
  `post_history` rows or change idea status.

### Removed
- Publish paths: platform `post()`/`batch_post()`, submit clicks, post-submit
  verification and retry-on-submit loops.
- Token authentication: `*_AUTH_TOKEN` settings, handler constructor params,
  and `.env.example` token keys.
- Dead modules: `ai/rewriting/`, `ai/analysis.py`, `ai/planner.py`,
  `agents/posting_secretary/`, `core/security.py`, `core/db/`,
  `core/posting_routine.py`, `apps/worker/`.
- Unused dependencies: `apscheduler`, `pandas`, `psycopg[binary]`, `redis`,
  `sqlalchemy`.

## [0.9.0] - 2026-12-11

### Added
- Increment campaign INC-01..INC-17: a single synchronous SQLite store façade
  (`store_idea`, `approve_idea`, `record_post`, `get_post_history`) replaces the
  Postgres-era async pool; the dashboard, scheduler, and manual CLI share it.
- Scheduler: platform pause, rolling cooldown from `post_history`, exponential
  retry backoff, attempt budget with terminal `failed`, per-platform readiness.
- API: `POST /api/ideas` (201), `GET /api/ideas?status=`, approve and post
  history routes, `/api/health`.
- Operator CLI recipes in `justfile` and packaged entry points
  (`autonomedia-ideas`, `autonomedia-scheduler`, `autonomedia-serve`).
- CI runs ruff, mypy, unit, and integration jobs; integration drives the real
  SQLite file façade end to end.

### Changed
- Status vocabulary centralized in `src/autonomedia/core/status.py`; statuses
  are bound as SQL parameters.
- Logging moved to stdlib configuration in `src/autonomedia/core/logging.py`.

### Removed
- Dead duplicates archived under `_archive/` and untracked build artifacts
  (`src/autonomedia.egg-info`).
- Postgres/asyncpg integration suites and tests pinned to the archived
  `src/web` templates.

### Verified
- Default suite: 110 passed, 1 pre-existing xpassed (network-dependent AI
  golden master).
- Integration: SQLite façade round trip, cooldown skip, retry exhaustion.
- E2E: 7 Playwright use-case tests pass with Chromium installed.
- `ruff check src/` and `mypy` clean.

---

## [0.8.2] - 2026-08-26

### Added
- M18S5: Infrastructure Health Dashboard Verification Protocol Optimization
  - Browser-based React component validation via Playwright E2E testing
  - Environment variable BASE_URL usage in all test scripts
  - Zero hardcoded localhost:8000 references in test files
  - Generated verification protocol M18S5V.md
  - Only allowlist files modified, denylist files remain untouched
  - Browser-based React component validation replaces static HTML pattern matching
  - Infrastructure Health Dashboard with React component integration
  - Client-side React rendering via Babel/CDN

### Fixed
- Test implementation contract mismatch resolved for client-side React architecture
- Environment variable substitution in test scripts

### Verified
- All M18S5 tests pass with server running
- Playwright E2E tests implemented for React component validation
- Metadata validation passed for all M18S5 artifacts

---
## Implementation Status

### Completed Milestones (M1-M15)
All milestones in the project's roadmap have been completed and archived:
- **M1-M4**: Foundation & Browser Setup (completed 2026-05-18)
- **M5-M6**: AI & Assembly Line (completed 2026-05-18)
- **M7**: Moderation & Guardrails (completed 2026-05-18)
- **M8**: Domain Extraction & UX (completed 2026-05-18)
- **M9**: Platform Health & Analytics (completed 2026-05-18)
- **M10**: Autonomous Runtime (completed 2026-05-18)
- **M11**: Observability & Self-Healing (completed 2026-05-18)
- **M12**: Granular Platform Verification (completed 2026-06-28)
- **M13**: Ready to Publish Platform Visibility (completed 2026-06-28)
- **M14**: Daily Posting Routine with Randomized Intervals (completed 2026-06-16)
- **M15**: Cross-Platform Expansion (completed 2026-07-11)
  - Unified platform abstraction layer with `post()` API
  - Platform-specific task handlers for LinkedIn, X, and Mastodon
  - Platform requirements documentation created
  - Platform constraints API with character limits
  - Content adaptation utilities
  - Production deployment and monitoring documentation
  - Known limitations: integration test fixes pending, OAuth 2.0 flows as placeholders

### Active Development
The project has transitioned from active milestone development to stabilization and integration testing. Current focus includes:
- **Verification**: Comprehensive test coverage across all milestones
- **Integration**: Ensuring smooth interaction between milestone components
- **Documentation**: Consolidating and clarifying project documentation
- **Review Process**: Systematic review and archival of completed milestones

### Next Steps

Future roadmap includes:
- M16: Multi-tenant Account Management (per-account profiles, OAuth token management)
- M17: Content Routing & Syndication (routing rules, multi-platform scheduling)
- M18: Advanced Analytics & Memory (engagement tracking, semantic memory context)
- Agent2Agent Management Layer
- TTS & STT Management Layer
- Social Awareness Layer for Topic Injection

# Changelog

## [0.8.1] — 2026-08-24

### Added
- Repository normalization via `bootstrap-project` skill:
  - `.agent/guidance/` — Python stack-specific agent guardrails
  - `docs/templates/` — documentation template directory
  - `.pre-commit-config.yaml` enhanced with `ruff` and `mypy` hooks (was only sensitive-file check)
- `.omp/config.yml` — canonical project configuration (project_id, mode, tooling, dev commands)
- `docs/EXPERIENCES.md` — meta-learning ledger for framework friction and skill updates
- `docs/DOCUMENTATION_GAP_ANALYSIS.md` — gap analysis against AEF canonical docs

### Fixed
- `README.md`: corrected broken doc references (`RUNTIME.md`, `STRUCTURE.md` → `docs/DATA.md`, `docs/ROADMAP.md`)
- `AGENTS.md`: aligned architecture map and development protocol with canonical AEF conventions

### Removed
- Stale `.bak` files: `docs/FRAMEWORK.md.bak`, `docs/FRAMEWORK.md.bak2`, `src/autonomedia/core/platform/__init__.py.bak[23]`, `tests/integration/health_endpoint_test.py.bak`
- Duplicate `.gitignore` entries for `runtime/`, `browser_data/`, `artifacts/`, `storage/`

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.8.0] — 2026-07-11

### Added
- M15: Cross-Platform Expansion
  - Unified platform abstraction layer (`PlatformHandler.post()` API)
  - `get_platform_constraints(platform)` function for character limits and validation rules
  - `adapt_content_for_platform(content, platform)` for multi-platform content adaptation
  - Platform-specific task handlers for LinkedIn, X/Twitter, and Mastodon
  - Platform requirements documentation (`docs/platform_requirements.md`)
  - Production deployment guide (`docs/deployment_guide.md`)
  - Troubleshooting guide (`docs/troubleshooting_guide.md`)
  - Platform management CLI (`scripts/platform_management.py`)
  - Monitoring utilities (`scripts/monitoring/__init__.py`)
  - `get_rate_limit_status()` method implemented in all platform handlers
  - 21 HTMX-driven web app route handlers implemented in `src/web/app.py`

### Fixed
- XHandler.format_tweet() now returns formatted tweet string (M15I1)
- PlatformHandler base class includes abstract `get_rate_limit_status()` method (M15I1)
- Web app registry file path corrected for proper resolution (M15S6I1)
- Approve button logic fixed to check for "idea" status (M15S6I1)
- Platform health field mapping updated to convert boolean to status string (M15S6I1)
- LinkedInHandler typo fixed (M15I1)

## [0.7.2] — 2026-06-28

### Fixed
- Consolidated duplicate verification parsing logic into shared utility `src/autonomedia/core/utils/verification.py`
  - `parse_verification_status()`: handles string/dict parsing from DB
  - `is_platform_verified()`: checks platform verification status
  - `get_platform_verification()`: gets platform data with defaults
  - `get_verified_at_timestamp()`: extracts timestamp for sorting
- **Optimized Query**: Pushed verification status filtering and sorting to the database using JSONB operators in `_get_verified_content` function in `src/autonomedia/core/posting_routine.py`.
- **Added Index**: Created `idx_content_verified_mastodon` index on `content.verification_status` for efficient querying.

### Verified
- All tests passing after refactoring

## [0.7.1] — 2026-06-28

### Fixed
- M13 template data model mismatch: `verification_status["platform"]["verified"]` instead of `verification_status["platform"] == true`
- Updated dashboard.html and content_row.html to correctly access nested verification structure
- Fixed test assertions to match production data format (nested dict with verified/verified_at/expires_at)

### Verified
- All 48 M12/M13/M14 tests passing
- Per-platform badges render correctly in dashboard and rewrites views

## [0.7.0] — 2026-05-25

### Added
- M13S2: Backend Query Modifications
  - `/rewrites` endpoint now includes `ready_to_post` status items
  - Added `/prepared-content/{id}` read-only endpoint for per-platform content preview
  - Approve endpoint filters to only healthy platforms (`platform_health.is_healthy = TRUE`)
  - Unqueue action clears `verification_status = '{}'::jsonb`
- M13S3: Frontend Ready to Publish Per-Platform Rows
  - Per-platform row rendering in dashboard Ready to Publish section
  - Content preview truncated at 100 chars with `text-xs` styling
  - Green badge for verified platforms, gray for unverified/pending
- M13S4: AI Rewrite Dashboard Verified State
  - Platform Status column shows per-platform verification badges
  - Platform labels on badges (e.g., "Mastodon: Verified - In Queue")
  - Graceful handling for malformed verification_status JSON

### Fixed
- M13S2 fixes applied during review:
  - Added `FOR UPDATE` to status check for atomic concurrent approvals (TC07)
  - Consolidated redundant platform filtering into single-pass logic
  - Added logging for unhealthy platform exclusions
- Updated UI for per-platform verification and post-queueing.
- Updated task handling in Posting Secretary and added stale-task cleanup.
- Updated documentation: TASK PLAN, M12 milestone spec, UI templates.
- Minor bug fixes (NameError, typo handling).

## [0.6.0] — 2026-05-23

### Added
- AI Rewrite Adapter (`RewriteProvider`) with Gemini fallback chain
- Assembly Line state machine (idea -> approved -> prepared -> published)
- `PostingSecretary` (AI Worker) & `PostingExecutor` (Browser Worker)
- CRUD Dashboard with delete-confirmation and form validation

### Fixed
- Migrated schema to support stateful content staging
- JSONB content parsing in dashboard
- Resolved Gemini 404 deprecation via dynamic fallback models

## [0.5.0] — 2026-05-23

### Added
- Persistent Playwright browser sessions for Mastodon publishing
- Compose automation with post verification loop
- Screenshot observability for debugging
- Runtime/profile isolation for worker-oriented execution

### Architecture
- Runtime state moved outside `src/`
- Human-approved git workflow enforced
- Worker-oriented execution model introduced

### Known Issues
- Selector fragility in Playwright automation
- No retry queue for failed posts
- No structured persistence layer

## [0.4.0] — 2026-05-22

### Added
- persistent Mastodon browser profiles
- autonomous post publishing
- screenshot verification pipeline
- structured worker runtime

### Fixed
- deterministic filesystem path resolution

### Architecture
- migrated to src-layout
- established observability layer

### M8-M11 Summary
Completed autonomous operations cycle: UX (M8), Platform Health & Analytics (M9), Runtime Autonomy (M10), and Observability/Self-Healing (M11).

### M12 Summary (Completed 2026-06-28)
- `verification_status` JSONB column on `content` table for per-platform approval
- `PostingSecretary.process_verified_content()` filters by verification status
- `/review/{id}/approve` endpoint sets verification status and transitions to `ready_to_post`
- `/remove-from-queue/{id}` endpoint provides operational control for queued items
- Platform dispatch integration for Mastodon