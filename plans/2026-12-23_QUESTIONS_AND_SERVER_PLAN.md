# Plan — Questions, notes, and a home on a server

Date: 2026-12-23
Status: **phase A agreed 2026-12-24 as the next milestone (M41); A1 shipped as v0.48.0, A2 as v0.50.0, A3 as v0.51.0.**
**B1 shipped as v0.57.0, C1 as v0.58.0. Phases C to E were reviewed on 2026-12-29: section 12 holds
where it differs from the sections before it.**
Checked against v0.47.0 (M40 closed, schema v24). Each slice starts on operator
confirmation. A1 is described in `docs/specs/M41S1.md`, A2 in
`docs/specs/M41S2.md`, A3 in `docs/specs/M41S3.md`; where they differ from this plan,
the spec holds.

This repository is public: no server address, hostname or security detail here.

## 0. Why

AI can reword what the operator thinks; it cannot have the experience. The best
raw material is already produced every day, in calls, notes to self and
comments, and is then lost. **Darkwire should ask a good question, take a short
answer, and turn it into a draft that says only what the operator said.**

```
trigger → question → answer → idea → drafts → review → scheduler
 (code)   (template)  (operator)  └──── all of this exists today ────┘
```

Only the first three steps are new.

## 1. What the operator chose

| Topic | Answer |
| --- | --- |
| Questions from Darkwire | the main feature: better and original content |
| Buying a tool | no; build it, free to run, perhaps monetise later |
| Linking content to bookings | no; links serve several projects, referrals and friends |
| Automatic theme detection | nice, but would grow too complicated: parked |
| Notes to self | through a Telegram bot, only what is sent on purpose |
| Voice notes | yes, in Turkish or English |
| Hosting | the operator's own server; server work lives in a separate project |

## 2. Rules

1. **Reuse before adding.** Each phase names what it reuses.
2. **Code chooses, AI only words.** Code decides when to ask and which question.
   Everything works with AI off.
3. **An answer is private until the operator makes it an idea.** Only then may its
   text go to the AI gateway, which can pass it to outside providers.
4. **Nothing invented.** A draft from an answer adds no fact, number or name.
5. **Never nag.** One question a day at most, skipping costs one tap, and three
   skips in a row make it weekly until one is answered.
6. **No new path to publishing.** Answers go through the same review and scheduler.

## 3. What exists and is reused

| Need | Already there |
| --- | --- |
| Read link, tags, brands and category from raw text | `quick.py` |
| Write drafts in the background | `writing.py`, job `write` |
| Add a new angle to an existing topic | `campaigns.py` |
| Background work, retries | `worker.py`, `core/jobs.py` |
| Permissions per front end | `actions/registry.py` (`ORIGINS`) |
| One question visible each day | Today's cards (`today.py`) |
| Reactions to answer to | `results.py` (best posts), the Inbox (`engagement/`) |
| A page's place and the command box | `views.js`, `commands.js` |
| `#ad` and slower rhythm for referral links | categories (`disclose`, `cooldown_hours`) |
| Approve, reject, undo | `review_steps.py` |

## 4. Design

### 4.1 Data: two small tables (schema v25 for notes in A1, v26 for questions in A2)

| Table | Main columns |
| --- | --- |
| `notes` | `id`, `text`, `source`, `created_at`, `edited_at`, `dropped_at`; `question_id` from A2, `source_ref` from C1 (the same message is never stored twice) |
| `questions` | `id`, `trigger`, `subject_type`, `subject_id`, `text`, `language`, `parent_id`, `status` (open, answered, skipped, expired), `asked_at`, `closed_at` |

`ideas.source_note_id` names the note an idea came from; whether a note is used is worked
out from it, not stored (`docs/specs/M41S1.md`).

**An answer is a note with a `question_id`.** Notes and answers therefore share one
inbox, one screen and one way to become an idea.

Not reused on purpose: `suggestions`. A card there names an action to run; a
question waits for text. Mixing them would weaken both.

### 4.2 Modules

- `core/database/notes.py`: store and list notes; ideas are made by the existing box.
- `questions/`: `triggers.py` (pure rules, no I/O), `templates.py` (the wording),
  `job.py` (worker job `question`: at most one open question).

Actions: `notes.add`, `notes.list`, `notes.edit`, `notes.drop`, `notes.restore`, `questions.current`,
`questions.answer`, `questions.skip`. Notes and answers are private, so
the actions are refused to the `agent` and `chat` origins.
The present classes cannot express that: `agent` may run every `read`. A new
class, `PRIVATE`, held by `operator` (and later `telegram`), solves it.

### 4.3 Which question

| Trigger | Fires when | Example | Slice |
| --- | --- | --- | --- |
| Gap | a campaign has had no new angle for 30 days | "What changed in *X* since you last wrote about it?" | A2 |
| Opinion | nothing else fires; from a list the operator can edit | "What does everyone in your field get wrong?" | A2 |
| Note | a note is 1–7 days old and unused | "You wrote this on Tuesday. What made you think it?" | A2 |
| Reaction | a post did far better than usual, or got a thoughtful reply | "This one struck a chord. What would you say next?" | A3 |
| Call | the operator says a call ended | "What did they ask that others also wonder?" | C2 |

- Order: call, reaction, note, gap, opinion. The same subject is not asked
  about again for 30 days.
- Templates exist in Turkish and English. The language follows the note, or a
  setting.
- Call questions remind the operator to leave client names out. Darkwire never
  receives the booking itself.

**One follow-up, never a chain.** After a short answer, code may ask "Can you give an
example?" or "What would you do instead?". The limit is one, fixed in code.

### 4.4 From answer to draft

1. *Make a draft* turns the note into a one-shot idea through the quick box's
   reader. The note keeps the operator's words; the idea points to it.
2. It offers to join a matching campaign as a new angle; it never joins by itself.
   A joined answer can later replace a tired repeat, so original text grows while
   the number of posts does not.
3. The `write` job makes the usual drafts, unapproved, with an instruction to keep
   the operator's wording and add no facts.
4. **Said-by-you check, in code:** numbers, links and brands in a draft that
   are not in the answer are marked in review. It cannot catch every invented claim;
   the operator's review does that.
5. Review shows the answer beside the draft.

**Unknown:** how good the gateway's models are in Turkish. Test ten answers in A3.

### 4.5 Telegram: a front end, not a second brain

- A package `telegram/` beside `web/` and `cli/`, using `httpx` (already a
  dependency). It only calls actions.
- **It fetches messages (long polling); nothing calls in.** No public address is
  needed, so it works on the Mac and on the server.
- A new bot. Telegram allows one receiver per bot.
- It accepts one user id, in a private chat, and ignores everyone else.
- The token stays env-only; it must not appear in logs (it is part of
  Telegram's request address).
- New origin `telegram`: `read`, `draft`, `private`. `approve` comes only in C3.
- Telegram keeps undelivered messages for 24 hours. A longer outage loses notes,
  so an alert fires when polling has failed for 6 hours.
- Bot chats are not end-to-end encrypted. The bot says so on first use.

### 4.6 Server

One process, one SQLite file, one copy. The image holds no secret and no data.

- Compose with two services: Darkwire and the AI gateway. Its port is published on
  the server's loopback only, because the dashboard has no login.
- **API publishing only at first.** The `playwright` package stays (it is imported at
  start); the browser itself is left out. A platform that needs the
  browser must say so clearly instead of failing at publish time.
- `runtime/` and `storage/` on a permanent volume. The app runs as a normal user.
- The instance lock protects one database file, not two machines. The first start
  on a new machine is therefore forced to Off or Rehearsal until the operator goes Live.
- Backups are made by the existing verified backup and then copied off the server.

## 5. Phases

Phase A is milestone M41: A1 = M41S1, A2 = M41S2, A3 = M41S3.

| Phase | Slice | What the operator gets | Size |
| --- | --- | --- | --- |
| **A. Questions** | A1 | Notes inbox: write a note, make it an idea | M |
| | A2 | One question on Today: answer, skip, or later | M |
| | A3 | Follow-up, reaction trigger, said-by-you check, Turkish test | M |
| **B. Server** | B1 | Container that passes the checks; first-start safety | M |
| | B2 | Rehearsal on the server, then the switch (with the VPS project) | M |
| **C. Telegram** | C1 | Send text or a link: it lands in the notes inbox | M |
| | C2 | The daily question arrives there; `/call` after a meeting | S |
| | C3 | Approve or reject one draft at a time, with undo | M |
| **D. Newsletter** | D1 | A monthly issue filled from posts and answers; copy as text | M |
| | D2 | Send it to Mailchimp as a draft; never sends by itself | S |
| **E. Extras** | E1 | Voice notes, transcribed locally | M |
| | E2 | Link list per project: owner, expiry, reminder | S |
| | E3 | Reaction screenshots kept as proof of who noticed | S |

**Order.** A needs neither Telegram nor the server, so it tests the main idea first.
B waits for server backups, which the VPS project can do at the same time as
A. C works on the Mac too, but is only dependable once B is done.

### Done when

- **A:** with AI off, a question appears, is answered, becomes an idea and reaches
  review. With AI on, no draft holds an unmarked number that the answer lacks.
- **B:** a restored backup starts on the server; the queue matches the Mac's; a second
  copy cannot go Live by accident; the Mac copy is stopped.
- **C:** a stranger's message stores nothing; the same message twice makes one note;
  a restart loses none sent in the last 24 hours.
- **D:** an issue can be finished with Mailchimp switched off.

### Stop or go after A

Use A for three weeks before building more on it. Proposed bar:

- at least half of the questions are answered, and
- at least two answers a week become approved posts.

Below that, change the questions, not the channel, and try once more. If the
operator says the only obstacle is having to open the dashboard, go to C.

## 6. Rules in this repository that must change first

| Where | Today | Needed | Phase |
| --- | --- | --- | --- |
| `AGENTS.md`, AI policy | question wording is not permitted | nothing while templates are used; amend only if AI words questions | later |
| `docs/SPEC.md`, non-goals | excludes "container deployment" | allow one container, one copy | B1 |
| `docs/deployment_guide.md` | says no image exists; lists Telegram variables no code reads | describe both truthfully | B1, C1 |
| `actions/registry.py` | two limited origins | class `PRIVATE`; origin `telegram` | A1, C1 |

## 7. Risks

| Risk | Answer |
| --- | --- |
| Questions become one more chore | one a day, easy skip, weekly after three skips, stop-or-go check |
| More drafts for a review pile that was already too long | answers can replace repeats; caps do not change |
| Private or client details reach an AI provider | nothing is sent before *Make a draft*; reminder on call questions |
| Two copies post the same text | first start never Live; Mac stopped before the switch |
| A stolen phone controls the bot | no approval before C3; then one draft at a time, with undo; never settings or Live |
| Two sessions edit the same files | one session per slice; `git status` clean first |
| CI was red from 2026-12-16 on, so a new failure would go unseen | the last failing test is fixed; green again on 2026-12-24, before A1 |

## 8. Parked

Automatic theme detection (a tag on three notes may trigger a question instead),
booking attribution, automatic Cal.com link, Turkish and English twin posts, Telegram
Mini App, a readers' or people list, Paragraph.

## 9. Decisions for the operator

| # | Question | Proposed |
| --- | --- | --- |
| 1 | Which phase first? | **answered 2026-12-24: A** |
| 2 | Language of the questions | the note's language; otherwise English |
| 3 | When does the daily question appear? | late afternoon |
| 4 | Language of the posts from a Turkish answer | ask each time at first |
| 5 | Should the repository stay public, and under which licence? | **answered: public, AGPLv3** (2026-12-23) |
| 6 | Newsletter language | **answered 2026-12-29: English** |

## 10. Not verified

- That Darkwire starts and publishes with no browser installed.
- That the AI gateway's image runs on the server's processor type.
- Quality of Turkish drafts and of local Turkish transcription.
- That Mailchimp's free plan allows creating drafts through its API.
- That a Threads or Lens token moved to another machine keeps renewing.

## 11. Sources

- Telegram [Bot API](https://core.telegram.org/bots/api): 24-hour storage, one way of
  receiving at a time. Telegram [FAQ](https://telegram.org/faq): only secret chats are
  end-to-end encrypted.
- Coolify [rolling updates](https://coolify.io/docs/applications/deployments/rolling-updates):
  not used for Compose apps.
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp): memory per model.

## 12. Review of 2026-12-29

Checked against v0.58.0. Nothing here is being built; each slice starts on the operator's yes.

### Decided by the operator

| Question | Answer |
| --- | --- |
| May the bot show things, not only take them in? | **yes, both ways:** the operator's own notes, questions and drafts may appear in the chat |
| Newsletter | Darkwire only prepares the issue, in **English**; the email tool is chosen later |
| Import of an exported Telegram chat | **dropped:** nothing worth importing |
| Who reacted to something | a **name and a link** are enough; no screenshots for now |

The first answer replaces "the bot repeats none of their words" (`docs/milestones/M45.md`, Decisions)
for the operator's **own** words. Proposed limits, to settle in the spec of M45S4:

- Other people's words are never sent to the chat; the bot names the note and links to nothing.
- Text goes only to the connected owner, in the private chat, and never into a log or an event.
- The bot says once more, before it first shows a text, that Telegram can read bot chats.
- Showing is not acting: a right to approve comes only with M45S5, on a yes of its own.

### What is left

| Order | Slice | Scope now | Was |
| --- | --- | --- | --- |
| 1 | M44S2 | going live, first posts watched | B2 |
| 2 | M45S2 | notes: search, tags, merge, split; **where it was said and who reacted** (name, link); questions answered and what became of them, as numbers | new |
| 3 | M43S4 | *Share this post* after an article is live | other plan, B4 |
| 4 | M45S4 | the daily question in Telegram, answered there; `/call` after a meeting; alerts | C2 |
| 5 | M45S5 | approve or reject one draft at a time, with undo | C3 |
| 6 | D1 | the monthly issue: the month's posts, articles and answers, as English text to copy | D1 |

- **One question a day stays the limit.** "One old note a day" (M45S4) is left out: the daily
  question already asks about notes.
- **`/call`** was missing from M45S4. Calls are the best source of questions (section 4.3).
- **Where and who:** the operator's strong comments on Instagram, X and Facebook can be sent to the bot,
  but the note does not say where they stood or who answered. Only what the operator sends is kept; nothing is
  collected from those platforms.
- **Numbers for the stop-or-go check** (section 5) are shown nowhere yet, so it cannot be judged.
- D1 is not blocked by the others and touches few of their files.

### Dropped, shrunk or parked

| Slice | Now | Why |
| --- | --- | --- |
| M45S3, chat import | dropped | the operator's answer |
| D2, drafts in Mailchimp | parked | the email tool is not chosen |
| E1, voice notes | parked | transcription may need more memory than the container has; test first. Phone dictation works today |
| E2, link list | shrunk: an end date and a warning for a broken link | the rest exists as categories and referral links |
| E3, reaction screenshots | dropped for now | name and link in M45S2 |

### Open

- **AI on the server.** `compose.yaml` turns the model off. Drafts are then the operator's own text, unchanged:
  nothing is refreshed, and an English post from a Turkish note is not translated. Proposed: after going live,
  in a small release of its own.
