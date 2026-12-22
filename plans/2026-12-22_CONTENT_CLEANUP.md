# Proposal — a smaller, slower, cleaner content library

Date: 2026-12-22
Status: Step 0 done 2026-12-22 (§10); the later steps are proposed. Companion to
`2026-12-22_UX_PLAN.md`; answers its three open decisions (§8 there).

## 1. The result in numbers

| | Now | Proposed |
| --- | --- | --- |
| Entries in the list | 28 ideas | 12 active campaigns, 6 waiting for you |
| Texts in rotation | 28 | 17 angles |
| Regular posts per week, all platforms | about 140 | about 26 |
| New texts to approve per week | over 100 | about 7, on 4 screens |
| Drafts waiting for you | 265 | at most one per angle that is due |

## 2. Problems found in the texts

1. **`#ad` is on the wrong posts.** The project plan (`autonomedia-mvp-plan-v4`,
   "Disclosure") wants it on every referral post. The code
   (`content/render.py`, `DISCLOSURE_TYPES`) puts it on *SelfPromotion*. All 147
   current referral drafts lack it; 135 drafts about your own projects carry it.
   The US FTC treats a commission as something to disclose clearly in the post.
2. **Four ideas have no text**: IONOS, RheaFinance, BuyMeCoffee and one Grass
   entry. The approved draft is only a name and a link. For the others the model
   invented your experience: "I've been trying out Grass Ref and it's
   surprisingly smooth", or a product called "ION3".
3. **Links that need a look:** Kalshi says "referral link below" but has none;
   CoinTerminal points to the general affiliate page without a personal code;
   BuyMeCoffee points to a page of its *studio*, not to a public profile;
   Binance's code ends in a stray `%20`.
4. **Limitless** describes a tool for reflection and human potential, but links
   to `limitless.exchange`, a prediction market. Possibly two different products.
5. **MetaMask** is bitter irony about betting on wars. The model turned it into
   cheerful advertising: "Exciting news!" That should not go out in your name.
6. **23 drafts are cut off mid-sentence** ("newsletter for futu…"), because the
   text was longer than the platform allows.
7. **Two drafts contain leftovers of the model's notes** ("BariaDAO is used?
   Yes. *", "(298 charac..."). One is still current, on a paused idea.

## 3. The proposed library

Active: each angle returns every 4 weeks unless noted.

| Campaign | Angles kept | What changes | Shown |
| --- | --- | --- | --- |
| **Your own work** | | on all 8 platforms | |
| Teaching | 004 how people really use tech · 013 honest talk about blockchain | – | every 2 weeks |
| BariaDAO | 001 + 011 joined: growing without rush · 018 no fake urgency | 001 and 011 say the same | every 2 weeks |
| Personal Website | 008 independence · 017 owning your space | – | every 2 weeks |
| Linktree | 006 connected in one place · 015 a map of my work | – | every 2 weeks |
| digiTale Journey | 009 + 021 joined: research outside academia | both tell the PhD story | every 4 weeks |
| **Referral links** | | with `#ad` | |
| Audius | 010 owning your music · 020 my drone tracks | angles alternate, 8 weeks each | every 4 weeks |
| Grass | 014 (005 rests, empty entry archived) | 3 entries become 1 | every 4 weeks |
| MetaMask | 003 + 019 joined, needs your tone | same news twice | every 4 weeks |
| Farcaster, Binance, Lombard, TaskOn | one each | link and `#ad` fixes | every 4 weeks |

Waiting for you (paused, nothing lost):

| Campaign | Missing |
| --- | --- |
| IONOS, RheaFinance | one or two honest sentences of your own |
| BuyMeCoffee | a text and the public link |
| Kalshi | the referral link |
| CoinTerminal | a link with your code |
| Limitless | which Limitless is meant |

Without a text of yours, no draft is written: the model may only reword what
you said.

## 4. What each platform gets

| Platform | Regular posts a week | Room left for one-shots a week |
| --- | --- | --- |
| Mastodon | 4 | 24 |
| X | 4 | 17 |
| Threads | 4 | 17 |
| Bluesky | 4 | 38 |
| LinkedIn | 3 | 4 |
| Facebook Page | 3 | 11 |
| Farcaster | 2–3 | 18 |
| Nostr | 2–3 | 25 |

- Every platform has regular content at least every three to four days.
  Farcaster and Nostr reach that only because all own-work campaigns are added
  to them; today they carry two ideas and one.
- Room is today's daily limit minus the regular posts.
- **One-shots go first.** When a one-shot and a regular post want the same
  slot, the regular one moves back.
- The same campaign is spread over several days, not sent everywhere at once.

## 5. Revised texts without a bulky process

The operator's wish: no repetition, no heavy process, no loss of control.

**Refresh just in time.**

1. You approve an angle once: its *approved text*.
2. A few days before it returns, Darkwire writes **one** refreshed version of
   that text: same claims, new wording. Never earlier, never a second one.
3. It shows in Review as *old | new*, with changed words marked. `Enter` takes
   it, `e` edits it, `k` keeps the old text.
4. **No answer, no surprise.** An unread refresh never posts. The slot goes to
   something already approved, and the refresh waits.
5. The approved text may go out again only if you press `k`, not sooner than 60
   days after its last use, and never on X, whose rules forbid duplicate or
   very similar posts.

The existing earned auto-approval (M31) stays off for refreshes until you turn
it on for a category.

## 6. Fewer drafts to manage

| Measure | Effect |
| --- | --- |
| **Two texts per angle instead of eight.** A short one (Mastodon, X, Bluesky, Threads, Farcaster, Nostr) and a long one (LinkedIn, Facebook). Code adds each platform's handles, tags and link. You can still change one platform by hand. | about ÷ 3 |
| **No spares.** The reserve writes 2 extra drafts per idea and platform today; it becomes the refresh of §5. | about ÷ 2 |
| **Slower rhythm** (§3). | about ÷ 5 |
| **Bad drafts never reach you.** Cut off, model notes, a missing link, invented first-person experience ("I've been trying…" when your text does not say so): rewritten or dropped. | quality |
| **Old versions are hidden**, not listed, and stay in history. | list length |

In 4 weeks: 16 campaign turns, 28 texts (9 own-work angles with 2 texts, 3
referral campaigns with 2, 4 with 1). That is 7 texts on 4 screens a week.

## 7. Steps

**Step 0 — clean-up with today's features** (one confirmation, a backup first,
everything reversible, nothing deleted):

1. Fix the `#ad` rule: on for referral links, off for own work.
2. Set each kept idea to 28 days (Audius 56) and its longest gap to match.
3. Join 011 into 001, 021 into 009, 019 into 003: keep one, archive the other.
   Archive the empty Grass entry; 005 stays paused.
4. Pause the six campaigns waiting for you.
5. Add Farcaster and Nostr to the nine own-work angles.
6. Turn the reserve off, so nothing refills the pile.
7. Withdraw the approval of the drafts that are only a name and a link.
8. Set aside every other draft that is not approved, except the newest per
   active angle and platform. 78 of 265 remain, on 15 ideas.
   Referral drafts among them are written again, now with `#ad`.

**Then the plan's phases**, with this added:

- **M35** frequency and categories in New and Edit idea.
- **M36** review one idea at a time, two texts per angle, refresh just in time.
- **M38** real campaigns, so angles take turns by rule and not by dates.

Between Step 0 and M36, returning posts need their next text written by hand
from the idea (*Generate drafts*). At 28 days that is no pressure.

## 8. Needed from the operator

1. Go-ahead for Step 0, or changes to the table in §3.
2. The missing texts and links of §3, whenever convenient.
3. MetaMask: keep the irony, or leave the campaign out?

## 10. Step 0 as it was run

- Backup: `runtime/backups/autonomedia-20261222T174802688Z-manual.db`.
- 16 ideas active (14 at 28 days, 2 at 56), 8 paused, 4 archived. MetaMask is
  paused until its tone is decided, so there are 16 angles, not 17.
- 196 drafts set aside, none deleted. 83 drafts on 16 ideas wait for review: 5
  more than estimated, because texts already published count as spent.
- Joined ideas were not merged into one text: the second one is archived.
- The Farcaster and Nostr targets were added, but 15 of those pairs have no
  draft yet (*Generate drafts*).
- Found on the way and fixed: Mastodon drafts broke a word at character 200.
- Four approved Linktree texts (006) still carry the old `#ad`; the other
  approved texts were left alone, except one with a broken word (017, Mastodon),
  which is back in review.

## 9. Sources

- [FTC: Endorsement Guides, what people are asking](https://www.ftc.gov/business-guidance/resources/ftcs-endorsement-guides-what-people-are-asking).
  Read as a search summary; not legal advice, and rules in the EU and the UK
  have their own wording.
- [X: automation rules](https://help.x.com/en/rules-and-policies/x-automation) and
  [duplicate content](https://help.x.com/en/rules-and-policies/copypasta-duplicate-content).
