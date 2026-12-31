# Getting started: from an empty dashboard to a live channel

This guide takes one pass through ownwire: connect every platform, write
one idea, review its drafts, watch the first post go out on each platform,
and hand the rest to the scheduler. At the end each platform is **live**: it
is connected, checked and confirmed, and the scheduler may post there on its
own.

It is written for the dashboard at <http://127.0.0.1:8000>. Every step also
has a CLI form (`uv run autonomedia-ideas --help`). Detailed setup for each
platform, and the failure modes, are in [PLAYBOOK.md](PLAYBOOK.md).

```mermaid
flowchart LR
    A[Connect] --> B[Check] --> C[Brands] --> D[Idea] --> E[Drafts]
    E --> F[Review + approve] --> G[Publish now] --> H[Confirm first post]
    H --> I[Scheduler: Rehearsal] --> J[Scheduler: Live]
```

The interactive version of the publish path is
[diagrams/publish-flow.html](diagrams/publish-flow.html); the module map is
[diagrams/architecture.html](diagrams/architecture.html).

---

## 0. Before you start

1. **Start the app:** `just start` (dashboard and scheduler in one process). On a new copy, run
   `uv run autonomedia-ideas setup` once before. **Today** then asks for your timezone.
   On start it backs up the database and runs any pending migration.
2. **Switch the scheduler to *Rehearsal* while you set up.** It starts as *Off*; the switch is on **Today**.
   *Rehearsal* (`dry`) shows what it would post and posts nothing; *Off* chooses nothing;
   *Live* posts. Manual **Publish now** works in every mode, as long as
   publishing is enabled.
3. **Know the two publishing switches:**
   - *Publishing enabled* (`publish_enabled`, in Setup → Settings): no post leaves ownwire
     without it.
   - the switch on each card in Setup → Platforms (`publishable_platforms`):
     the platforms the scheduler and **Publish now** may post to.

   Both are operator-only: agents and chat cannot change them.
4. **Open the Suggestions view.** Its **Setup** card is your checklist. Each
   platform climbs five steps, and the card shows the next one and what it
   unlocks:

   | Step | Unlocks |
   |---|---|
   | Connected | ownwire can read your posts and numbers there |
   | Checked | drafts for that platform can be trusted to post |
   | First post confirmed | the scheduler may publish there |
   | Reserve full | recurring posts never wait for a rewrite |
   | Runway 14 days | you can take two weeks off without the queue running dry |

   A platform's trust level follows from these steps and the scheduler mode.
   It is *observe* (connected, no drafts yet), *draft* (it has drafts),
   *rehearse* (scheduler on `dry` or `live`, with drafts) or *live*
   (scheduler `live`, publishing on, platform publishable, first post
   confirmed).

## 1. Connect the platforms

Go to **Platforms**. Each card shows its route and what is missing. Prefer
the **Connect** button: it asks for no key, and ownwire stores the
credential in `runtime/api_tokens/<platform>.json`, readable by you only. A
value in `.env` still wins over a stored one. After editing `.env`, restart
the app.

| Platform | Easiest route | What you do |
|---|---|---|
| Mastodon | **Connect Mastodon** (OAuth) | enter your handle (`@you@mastodon.social`) or server, approve ownwire on its page, paste the code |
| Bluesky | **Connect Bluesky** (OAuth) | enter your handle, approve on Bluesky's page; the dialog then shows you as connected, no code to paste |
| Threads | **Connect Threads** (OAuth) | the dialog lists the Meta app steps; put `THREADS_APP_ID`, `THREADS_APP_SECRET` and `THREADS_REDIRECT_URI` in `.env` and restart; allow on Meta's page, paste the code or the whole address |
| Farcaster | **Connect Farcaster** | needs `NEYNAR_API_KEY` in `.env`; sign the signer request in the wallet holding your custody address, scan the QR code, approve in the Farcaster app |
| Nostr | **Connect Nostr** (signer app) | paste a `bunker://` address from nsec.app, Amber or nsecBunker, or scan the QR code; the app must be reachable when the scheduler posts |
| Lens | **Connect Lens** | open the dashboard in the browser that has your wallet extension; turn on *signless* in your Lens app first; enter your wallet address, pick the account if the wallet has several, and sign Lens's sign-in message (it cannot move funds). Posting also needs a Lens app that sponsors fees, which the default one does not: skip Lens unless you have one (see the [playbook](PLAYBOOK.md)) |
| X, LinkedIn, Facebook Page | Buffer | connect each network in Buffer, put `BUFFER_API_KEY` in `.env`, restart |

Notes:

- **Lens without your main wallet:** in your Lens app, add a fresh, empty
  wallet as an *account manager* (token transfers off) and sign in with that
  one. The CLI form is `uv run autonomedia-ideas lens-login --external`. The
  session renews itself while ownwire runs; after a week off, sign in again.
- **Nostr with a raw key:** `NOSTR_SECRET_KEY` in `.env` also works and wins
  over a signer app. That key *is* your identity and cannot be rotated.
- **Buffer's free plan** has three channels: spend them on X, LinkedIn and
  the Facebook Page, not on platforms that post directly.
- **Browser route** (any platform not switched to its API): **Browser sign-in**
  (**Connect** on X, LinkedIn and Facebook) opens a browser window and you sign in yourself. Read
  [Use with caution](../README.md#use-with-caution-browser-automation) first.
  X forbids scripting its website, so use Buffer for X.

Connecting switches nothing on. The dialog, and the card, then offer **Post here**: it posts
through the connection, turns the platform on and checks it. By hand, for Buffer for example:

1. **Setup → Platforms → Posts through:** choose *Official API* or *Buffer* on
   its card. It is saved at once.
2. **Platforms → Check** on its card. It should turn green with your handle
   and say "posts through the official API" (or "through Buffer").
3. **Turn the platform on:** the switch on its card.

**Remove platform** on a card wipes its browser profile and deletes the
credentials Connect stored. It never edits `.env`: if a token there still
connects the platform, the dialog says so.

## 2. Record your brands

**Brands** view: add every account you mention, with its handle on each
platform. In an idea, `{{brand:key}}` then becomes the right handle per
platform, or a hashtag where none is recorded. An unknown brand blocks
publishing until you add it, so ownwire never guesses a handle.

## 3. Write the first idea

Press `n`, paste your text and press `Enter`: ownwire reads link, hashtags,
category and platforms from it and shows them first. For the first round, press
**More…** to see and choose everything:

- **Topic:** a short name (only you see it).
- **Content:** what you want to say, with the link, using **Insert brand**
  for mentions.
- **Category and Repeats:** *One-shots* post once per platform, over a week
  (or *Once, right away*). *Own work* and
  *Referral links* repeat (every 4 weeks unless you change it) and fill in
  their platforms. Start with *Once, right away* for your first round.
- **Target platforms:** **Select all** for the first round, since each
  platform needs its own confirmed first post.

Press **Create Idea**. The drafts are written in the background. A language
model rewrites the idea for each platform when one is configured (`FREELLMAPI_*`
in `.env`); otherwise a deterministic template renders it. Either way, each
draft stays within its platform's limits.

**Optional: an image.** Choose it under **Image** in the full form, so the
drafts carry it (JPEG, PNG or WebP). ownwire strips its metadata and fits it to each
platform. Write the alt text, or press **Draft alt text with AI** and edit
it, then **Save alt text**. Save it before you approve: a draft carries the
alt text that was saved when it was approved, and a draft without one is
held. Threads, Farcaster, Nostr and the Buffer platforms get the image
through a Blossom host signed with your Nostr identity, so connect Nostr
first if you want images there. Drafts with an image are never approved
automatically.

## 4. Review and approve

**Review** shows one idea at a time, with a short text for the micro-blogs and
a long one for LinkedIn and Facebook. Click an icon to see the exact post on
that platform. Each draft runs five checks: the link is present, every brand is resolved,
only recorded mentions are used, it fits the character limit, and it is not a
near-copy of an earlier version. Only a failed check is shown.

- Read the texts. Press a text's number (or **Drop**) for one you don't want.
- Press `e` to edit a text, `r` for a new version. What you approved is
  exactly what posts.
- When an idea returns, the old and the new text stand side by side: `k` keeps
  the old one.
- Press `Enter` to approve the rest and open the next idea. `z` undoes it.

## 5. The supervised first post, once per platform

The scheduler never posts on a platform until you have watched one post go
out there and confirmed it. Do this once for each platform; the card's
**first-post checklist** tracks it.

1. **All drafts:** find the approved draft for the platform and press
   **Publish now**.
2. Wait for the result. *Published* comes with the post's link.
3. Open the link and look at the post.
4. **Platforms → Confirm first post** on that card. To take it back, press
   **Withdraw**: the platform then gets manual posts only.

Suggested order: start with the platforms that already work (for example
Mastodon or Bluesky), then the Buffer ones, then the signer-based ones
(Nostr, Farcaster, Lens).

If the result is not *Published*:

| Result | Meaning | Do |
|---|---|---|
| *needs review* | sent, but not proven; the platform is halted | open your profile; if it posted, don't retry. Press **Clear** on the halt banner when ready |
| *needs auth* | signed out; the platform is halted | reconnect it, clear the halt, retry |
| refused (`409`) | a gate failed, nothing was sent | the message names the gate: approval, brand, platform not publishable… |
| too soon (`429`) | inside the minimum publish interval | wait |

ownwire never retries an unclear result on its own.

## 6. Hand over to the scheduler

1. Stay on **Rehearsal** for a while. The **Scheduler** view shows the next due
   draft and why each other draft is waiting (a daily cap, a gap, the
   posting window, the link-reuse window, an image or alt text missing). The
   **Calendar** shows what it expects to post; drag a post to change its time.
2. When its choices look right, switch to **Live** on Today and confirm the dialog.
   From then on the scheduler posts at most one approved draft per tick,
   under your caps and gaps.
3. **Halt scheduler** stops every publish at once; approved drafts stay
   queued. A halted platform stays halted until you press **Clear** on the
   halt banner.

## 7. Keep it alive

- **Runway:** add a few **recurring** ideas. Shortly before one
  returns, a refreshed text waits in Review, so the queue does not run dry. The Setup card's last step asks
  for 14 days of runway.
- **Suggestions:** the weekly observer turns your own post history into
  cards: posting windows that work better, handles worth adding to the brand
  ledger, rewrite hints per platform. Accepting a card runs its action;
  nothing changes without your click.
- **Trust, step by step:** as you approve a scope's drafts unchanged, its
  band rises: *Familiar* sorts its passing drafts first, and *Trusted* offers
  "approve all passing". After enough clean days at Trusted, ownwire offers
  **Delegated** (auto-approve). You switch it on, and it is capped per day.
  It never covers a first post, a new link or handle, an edited idea or an
  image draft, and each automatically approved draft waits out a veto window
  before it can post.
- **Inbox:** replies, mentions and quotes from the API platforms. Open one
  to read it, then answer it where it lives; ownwire never replies for you.
  *Not interested* hides a sender.
- **Notes:** keep a thought before it is an idea; no model or agent reads it.
- **Articles:** write a text for your website, or make one from a note; every version is kept. ownwire checks it, you approve it, and **Publish** puts it on your site (set-up: `docs/PLAYBOOK.md`, *Publish an article*).
- **Site posts:** your website's posts in the Library, once you set *Your website* in Settings; **Share** one from there.
- **A question for you:** once a day on Today; your answer becomes a note. Skip it freely.
- **Topics:** on request, ownwire reads public feeds for your watch terms;
  **Use topic** starts an idea from one.

## You are done when

- every platform's Setup card shows *Connected*, *Checked* and *First post
  confirmed*, and its trust level reads **live**;
- the mode on Today is *Live*, with a next due draft and no halts;
- the Setup card shows a full reserve and 14 days of runway, once your
  recurring ideas are in place.

## Optional extras

- **Chat:** with a language model configured, **Chat** (key `c`) opens
  beside any page, answers from your data and proposes changes you confirm.
- **Find:** `Cmd K` or `Ctrl K` jumps to any page, idea, setting or command.
- **Agents:** an agent (Claude Code or another MCP client) can work through
  `uv run autonomedia-mcp` or `autonomedia-ideas do <action> --agent`. It may
  read, draft and suggest, never approve or publish. See
  [AGENT_GUIDE.md](AGENT_GUIDE.md).
- **Start at login (macOS):** `just install-agent`.
- **Backups:** `just backup` lists them; one is taken before every migration
  and daily.
