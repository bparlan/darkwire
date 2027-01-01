# **own**wire: brand context

Read this before you write or change any text a user, reader or customer sees,
and before you rename anything. Decided with the operator on 2026-12-29.

This file is public with the repository. Keep prices, margins, customers,
domains, servers and accounts out of it.

## Status

- **own**wire is the chosen working name. It replaces **Darkwire**.
- Since v0.59.0 the app and its documents say ownwire (step 1 of the rename guide
  below). What other services see, the repository and the server keep the old name.
- This file does not order a rename. Do each step below only when the operator
  asks for it.
- Older names: `Darkwire` (product, repository, container) and `autonomedia`
  (Python package, commands, settings, database).

## The set

| Part | Text |
| --- | --- |
| Name | **own**wire (plain: `ownwire`) |
| Tagline | **Your ideas never log off.** |
| Slogan | **Write once. Exist everywhere.** |
| Description | **own**wire keeps you present across your social networks with ideas you wrote yourself. Its agent shapes each idea for every network, you approve the words, and it keeps them posting for months. |
| One line | Your personal publishing agent: your ideas, on every network, for months. |
| For GitHub | An open-source publishing agent for one person. It drafts from your ideas, waits for your approval, then schedules, posts and brings ideas back across your networks. |

Where each part goes:

- **Tagline:** the largest text on a page, social profile headers. It is the feeling.
- **Slogan:** the second strong line, further down the page or on a card. It is the promise.
- **Description:** right after the tagline. It explains how it works.
- Never show the tagline or the slogan to a newcomer without the description
  or the one line close by. Alone they do not say what the product does.

## The idea behind it

People with good ideas have no time to be online. **own**wire lets them **exist**
on every network, for a long time, through ideas they wrote themselves.

- **Own:** your words, your accounts, your website, and your own server if you want.
- **Wire:** a channel from you to everywhere. It is not tied to posts only, so
  articles, an inbox or agents fit under the same name.

Explain it in this order: you write one idea; it becomes a text for each
network; you approve; it is posted over weeks; it comes back in new words. Then
say that many ideas and accounts run this way from one place.

Approval is one strong feature. It is not the headline: the operator turned
down "Nothing posts until you say yes" because it hides the other features.

**Who it is for:** founders, consultants and experts who publish under their
own name. Not for teams with shared accounts.

## Writing the name

- Always one word, "own" bold and "wire" light: **own**wire. In sentences too.
- All small letters or all capitals. Never a single capital: no "Own" + "wire"
  with a capital O, also not at the start of a sentence.
- In sentences use small letters. In web pages: "own" 600, "wire" 300.
- Where bold is impossible (page titles, addresses, commands, notifications,
  plain-text posts), write `ownwire`.
- Say "own wire". People may hear "Onwire", so spell it out in talks and video.
- Do not call it an "Owncast" product or use "cast": that is another project.

## Voice

- Plain, short sentences. Many readers are not native speakers or programmers.
- Speak to one person: "you", "your ideas".
- Say what happens, not how clever it is. No "revolutionary", "seamless",
  "supercharge", "10x".
- Calm and a little dry. No exclamation marks.
- No developer words on public pages, except where the reader is a developer.
- English and Turkish are the product's languages. The lines here exist in
  English only; do not translate them word for word, write new ones and ask.

### Words to use with care

| Word | Rule |
| --- | --- |
| agent, agentic | Fine in a description, when approval is named close by. Not in the tagline: beside social media it can suggest bots. |
| automated | Say what is automated: "it posts on time", "it brings ideas back". |
| digital representation, digital twin | Avoid. It sounds like an AI that pretends to be the person. Say "present in your own words". |
| everywhere | Fine as a feeling. In facts, name the networks or say "your networks". |
| numbers of networks | Can change. Never in a product, plan or feature name. |

### Claims that must stay true

- AI drafts and suggests. Fixed rules schedule and post. The model never
  decides that something is posted.
- An outside agent can read, draft and suggest. It cannot approve or publish.
- Nothing is posted without approval. The automatic approval mode is off until
  the operator turns it on, has a daily limit and leaves time to veto.
- A new wording for a returning idea needs AI writing to be on.
- The product never replies to people for the user.
- No invented customers, quotes, results or numbers. Mark samples as samples.

## Lines for marketing

All approved as raw material for posts, headers and ads. They are not
replacements for the tagline and slogan.

**Existing online**
- Log off. Stay present. *(first choice when the tagline does not fit)*
- Be there, even when you're not.
- Offline, and still everywhere.

**Your own voice**
- Everywhere, in your own words.
- Still you. Just everywhere.
- Your words. Your wire.
- Own your words. Own your wire.

**Lasting over time**
- Say it today. Be heard for months.
- Good ideas deserve a longer life.
- Think once. Echo for months.
- Write it once. Post it for months.
- Your best ideas deserve more than one afternoon.

**How it works for you**
- You think. It keeps you there.
- One mind. Every channel.
- Your own wire to every network.
- Stay on the wire. Stay off the grind. *(the line in the app today)*

**For founders and experts**
- You have the ideas, but not the hours to be online. **own**wire turns your notes
  into posts for each network, asks for your yes, and keeps you visible while
  you work.

## Look

The app's own style, everywhere. It should feel like a calm control room and
never scare people who do not code.

| Part | Value |
| --- | --- |
| Background | `#0a0a0a`, panels `#1a1a1a`, raised `#2a2a2a`, lines `#3a3a3a` |
| Text | `#f2f2f2`, quieter `#c4c4c4` |
| Brand red | `#d81f26`: main action, the wire, one strong band per page |
| State only | green `#00ff00` done, yellow `#ffff00` needs a look, `#ff3333` blocked |
| Type | Monospace for everything. App: SF Mono, Menlo. Web page: IBM Plex Mono |
| Logo | "own" bold, "wire" thin, no space. See below |
| Shapes | Square corners, thin lines, flat. No shadows, glow or gradients |
| Sign | One continuous red line, "the wire", that connects things |

### Controls

One set for the whole app, in `frontend/static/app.css`. A page adds no size, font or key style of its own; `test_controls.py` checks every page.

| Control | Look |
| --- | --- |
| Button | one font and weight; 28 px high |
| Menu button, tab | the same, 35 px high |
| Small button | 24 px, smaller letters: only in tables, in lists and for the texts of an idea |
| Main action | `primary`: filled with the accent colour, one per place |
| Dangerous action | `danger`: red frame |
| One of several, chosen | `aria-pressed="true"`: dark, with an accent line below, like the open page in the menu |
| Key | `<kbd>`: small, in a thin frame |
| Field, list to choose from | 28 px, like the button beside it |

### The logo

"own" carries the weight and "wire" is as thin as a wire. The change of weight
also shows where one word ends, so nobody reads "Onwire". Never swap the weights.

| Version | Where |
| --- | --- |
| **OWN**WIRE, capitals | Large and rare: page footer, banners, first slide |
| **own**wire, small letters | Everyday: the app's side panel, site header, social profiles, email, anything under 60 px |

- Capitals, Hanken Grotesk: "OWN" 900, "WIRE" 100 with its letters set closer
  (`letter-spacing: -.065em`; "OWN" has `-.02em`).
- Small letters: "own" 700, "wire" 100. Under 60 px "wire" is 300, or it disappears.
- White on near-black, or near-black on white. Never red, never on a photo.
- One version per view; the header and the footer of a long page may differ.

### Less is more

- One message per section: a short title, then something to see or try. A second
  sentence has to earn its place.
- Titles are short sentences with a full stop: "You approve every word."
- Remove what is only there to look clever.

Do not use green, yellow or bright red as decoration or to tell items apart:
readers look for a meaning. Label things with words.

## Rename guide

`git grep -il darkwire` lists every file. Sort each hit into one of these.

**1. Text people read: safe to change together**
- `README.md`, `docs/*.md` (not the history below), `docs/agent/SKILL.md`,
  the Archify JSON in `docs/diagrams/` (then rebuild its HTML).
- `frontend/public/index.html`, `document.title` in `frontend/static/views.js`,
  the messages in `frontend/static/*.js`. `fitWordmark()` in `rail.js` sizes the
  wordmark again by itself; look at the result.
- Messages and docstrings in `src/autonomedia/`, the assistant's introduction
  in `chat/converse.py`, the pull request text in `articles/publish.py`.
- Tests that pin these texts, screenshots in `docs/images/`, and the version
  notes in `docs/CHANGELOG.md` for the release that renames.

**2. Names other services see: change on purpose, then test**
- `CLIENT_NAME` in `apis/nip46.py`, `client_name` in `connect/flows.py`,
  `USER_AGENT` in `apis/__init__.py`, `source` in `apis/buffer.py`.
  Existing connections may keep showing the old name until they are made again.
- `SERVER_NAME` in `mcp_server/server.py`: agents' own settings may name it.
- The repository name: GitHub forwards old links, but the server's deployment
  and the CI badge name it.

**3. Names that hold things together: leave, or plan a migration**
- `darkwire:lens:` in `apis/lens.py` makes post ids. **Never change it.** The
  same post would get another id, which weakens the guard against double posts.
- The service, user and socket names in `compose.yaml`, `Dockerfile` and
  `scripts/checks/container_check.sh`: a live server uses them. A new project
  name can start with empty storage. Back up first and change it with the
  operator.
- `darkwire.chat.thread` in `frontend/static/chat.js`: a new key forgets the
  open chat. The `darkwire:*` page events must change in all files at once.
- The `autonomedia` package, commands and `AUTONOMEDIA_*` settings: a separate
  decision. The new name does not need it.

**4. History: never change**
- `_archive/`, `plans/`, `docs/archive/`, `AUDIT_*.md`, old `CHANGELOG.md`
  entries, finished specs and milestones, `tests/fixtures/schema/`.
- `darkwire` in test data that stands for a brand, a hashtag or a repository.

**Order:** 1 in one release, then 2, then the repository, then 3 if it is
wanted at all. Search again after each step and report what is left.
