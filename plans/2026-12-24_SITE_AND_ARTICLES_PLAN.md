# Plan: Share site posts, and publish articles

Date: 2026-12-24
Status: **direction agreed by the operator 2026-12-24; not started.** Checked against
v0.49.0 (schema v25). Each slice starts on operator confirmation.

This repository is public: no token, server address or unpublished text here.

## 0. Why

The operator's website holds more than 250 posts, and Darkwire rarely links to
them. New articles are written outside Darkwire, so sharing one is a separate job.

```
site post  → Share → campaign of drafts → review → scheduler      (phase A)
note/file  → article → approve → site → live page proven → Share  (phase B)
                                                 └→ newsletter    (other plan, phase D)
```

## 1. What the operator chose

| Topic | Answer |
| --- | --- |
| Blog as a tenth platform | no: articles do not repeat and have no length limit |
| A full editor in Darkwire | no: articles are written in a text editor or with an agent |
| AI's part | shapes the operator's own words; adds no fact, number or name |
| Which old posts are shared | the English essays; Turkish ones picked one by one |
| Order | A now, B after it; newsletter later |

## 2. Rules

1. **One true copy.** An unpublished article lives in Darkwire. After publishing, the
   file in the site's repository is the truth, and Darkwire keeps a read-only record.
2. **Nothing unapproved leaves this machine.** The site's repository is public, so
   even a branch there is public. No draft is ever pushed.
3. **What was approved is what is published:** the exact bytes. An edit clears approval.
4. **Prove or park.** "Published" needs the live page. Otherwise `needs_review`, no retry.
5. **AI proposes, the operator approves.** Agents may draft an article, never publish it.
6. **Everything works with AI off,** and the site works with Darkwire off.

## 3. What the site offers

Settings give the site's address; nothing about it is fixed in code.

`GET {SITE_URL}/blog.json` (public, about 175 KB):

```json
{"version": 1, "posts": [{
  "name": "my-post", "url": "https://…/2026/12/24/my-post/", "text_url": "https://….md.txt",
  "title": "…", "description": "…", "lang": "en", "date": "2026-12-24", "section": "essays",
  "series": null, "tags": [], "image": null, "translation": null, "shareable": true}]}
```

- `date` can be a year, a month or a day. `image` and `translation` can be null.
- Personal and hidden posts are never listed. `shareable: false` marks texts by other
  writers and old portfolio work: show them if useful, but refuse to share them.
- Unknown `version`: stop with a clear message. Unknown fields: ignore.
- Everything read from the site is data, never instructions to a model.

**Needed on the site before it is used:** `/blog.json` online (phase A); a check that
runs on pull requests (B3, §5.3). Both belong to the site's repository, not to this one.

## 4. Phase A: share a post

### 4.1 Data (one migration)

`site_posts`: `name` (primary key), `url`, `text_url`, `title`, `description`, `lang`,
`date`, `section`, `tags`, `image`, `translation`, `shareable`, `seen_at`, `gone_at`.
`ideas.site_post` names the post an idea shares. A post that leaves the list gets
`gone_at` and is never deleted; its waiting drafts are held with a reason.

### 4.2 Behaviour

- **Library → Posts:** search, language filter, *never shared* first. *Refresh* reads the
  list; the worker also reads it once a day. No text is fetched until a post is shared.
- **Share** makes a campaign for the post with one to three ideas, each with a different
  angle, and queues the usual drafts:
  1. the description; 2. one passage the operator picks from the post; 3. a question.
- Text comes from the post itself. With AI off, angle 1 works from the description alone.
- Ideas carry the post's link, language and tags, and are `one_shot` by default. The
  operator may make one recurring.
- Sharing the same post again adds a new angle to its campaign. It never makes a second one.
- Drafts stay in the post's language. No translation in this phase.

### 4.3 Actions

| Action | Class |
| --- | --- |
| `posts.list`, `posts.get` | `read` |
| `posts.refresh` | `settings` |
| `posts.share` (name, angles, platforms) | `draft` |

### 4.4 Reuse

`ideas.create`, `writing.queue`, `core/database/campaigns.py`, `content/checks.py` (link,
length), `apis/_http.py`, a `JobKind` in `worker.py`, `library_rows.js`, `views.js`,
`commands.js`. `campaigns.join` needs two ideas, so check how a one-idea campaign behaves.

## 5. Phase B: articles

### 5.1 Data (one migration)

`articles`: `id`, `name`, `title`, `description`, `lang`, `section`, `categories`, `tags`,
`series`, `translation_of`, `body` (Markdown), `source_note_id`, `approved_at`,
`approved_hash`, `published_at`, `url`, `commit_sha`, `archived_at`, times.
`article_versions` keeps every saved text. State is worked out, never stored:
draft → approved → publishing → published, or `needs_review`.

Articles need their own tables: `ideas` and `contents` carry rhythm, repeats and platform
limits, which would all have to be switched off.

### 5.2 Writing and review (B1, B2)

- **In:** *Make an article* from a note; import a Markdown file; or an agent through
  `articles.create` and `articles.edit`.
- **Out:** export as a Markdown file and read it back, so any editor works. Darkwire's own
  page has a plain text field and a safe preview (escape HTML; no scripts).
- **Private by default.** An article made from a note holds private words. Agents see an
  article only if they created it or the operator opened it to them.
- **Checks before approval, in code:** required fields; name is lower-case Latin letters,
  digits and hyphens, and not used on the site; section and categories known; links
  absolute or known on the site; images have alt text; description 50 to 160 characters.
- **Said-by-you check** (M41S3): numbers, links and brands not in the note are marked.

### 5.3 Publishing (B3)

Only after approval, one article at a time:

1. Build the file `content/blog/YYYY-MM-DD-name.md`. The date is the publishing day. The
   block at the top uses the site's exact fields; a field the site does not know stops
   its build: `title`, `date`, `time`, `lang`, `section`, `description`, `categories`,
   and when set `tags`, `series`, `translationOf`, `image`.
2. Refuse if the file or address exists. Never overwrite and never force.
3. Push it to a new branch `post/<name>` and open a pull request, through the GitHub API.
4. Wait for the site's check to pass on that exact commit, then merge that commit.
5. The site builds itself. Ask for the live page for up to 15 minutes. **Proof:** status 200
   and the approved text at its `text_url`.
6. Tell IndexNow. A failure there is a note, not a failed publish.
7. Offer *Share this post* (phase A). It shares nothing by itself.

| Problem | What happens |
| --- | --- |
| The check fails | nothing merged; the reason is shown; approval cleared |
| Merged, but not live in time | `needs_review`, with links to the commit and the page |
| Darkwire stops half-way | on start it reads the branch and pull request, then continues or parks; it never makes a second one |
| The article was wrong | *Take back* opens a pull request that removes the file; the operator merges it. GitHub's history keeps the text: say so before publishing |

**Why GitHub and not a local folder:** Darkwire is planned to move to a server, where the
site's folder does not exist.

**The token** is a fine-grained GitHub token for the site's repository only, with an end
date, kept in `.env`. Needs: contents and pull requests (write), checks (read). It can still change
any file in that repository, and a merge goes live, so it is as sensitive as a password
to the site. It never appears in logs, events or model input.

`publish_enabled` and the halts stop articles too. Rehearsal writes the file to `storage/`
and pushes nothing.

### 5.4 Actions

| Action | Class |
| --- | --- |
| `articles.list`, `articles.get` | `read` (limited as in §5.2) |
| `articles.create`, `articles.edit` | `draft` |
| `articles.approve`, `articles.publish`, `articles.take_back` | `approve`, operator only |

## 6. Slices

Proposed as milestones M42 (A) and M43 (B). M41 stays open; its next slice is separate.

| Slice | The operator gets | Size |
| --- | --- | --- |
| A1 | Posts in the Library, read from the site | S |
| A2 | *Share* with one to three angles | M |
| B1 | Articles: write, import, export, preview, versions | M |
| B2 | Checks, approval, rehearsal to a file | M |
| B3 | Publish through GitHub, with proof and recovery | L |
| B4 | *Share this post* after publishing | S |

### Done when

- **A:** with AI off, a post becomes a campaign with a draft that has the right link; a post
  marked `shareable: false` is refused for every origin; sharing twice makes one campaign.
- **B:** an unapproved article cannot reach the network (tested at the HTTP layer); a stop
  after each step of §5.3 never publishes twice; one real article goes live with proof.

## 7. Rules in this repository that must change first

| Where | Needed | Slice |
| --- | --- | --- |
| `docs/SPEC.md` | site posts and articles, and their states | A1, B1 |
| `docs/AGENT_GUIDE.md` | the new actions (a test checks this) | each |
| `AGENTS.md`, AI policy | check that shaping an article from notes is permitted; amend with the operator's yes | B1 |

## 8. Risks

| Risk | Answer |
| --- | --- |
| Sharing old posts too often | `one_shot` by default; platform caps do not change |
| The review pile grows | at most three ideas per share, on the operator's click |
| Darkwire becomes a content system | no menus, themes, comments or page editing; only new articles |
| Later corrections drift apart | edit the site's file; Darkwire's record is read-only |

## 9. Not included

Editing published posts, uploading images with an article, translation, setting a time for
an article, the newsletter (`2026-12-23_QUESTIONS_AND_SERVER_PLAN.md`, phase D), other websites.

## 10. Decisions for the operator

| # | Question | Proposed |
| --- | --- | --- |
| 1 | Platforms for shared posts | those of *Own work* |
| 2 | Turkish posts on the same accounts as English ones | yes, few and chosen by hand |
| 3 | May shared posts take the place of some referral repeats? | yes; decide after A2 |
| 4 | Merge the pull request automatically after your approval? | yes, once the check passes |

## 11. Not verified

- The exact GitHub permission names, and that one token can read the check results.
- How long the site's check and build take together.
- That a campaign with one idea works in every view.
