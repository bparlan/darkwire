# M40 - Closure Record

**Milestone:** M40 - Calendar, Inbox, Setup
**Closed:** 2026-12-24
**Contract:** `docs/milestones/M40.md`
**Specs:** `docs/specs/M40S1.md`, `docs/specs/M40S2.md`, `docs/specs/M40S3.md`
**Verification:** `docs/verifications/V-M40S1-01.md`, `docs/verifications/V-M40S2-01.md`, `docs/verifications/V-M40S3-01.md`
**Shipped:** v0.45.0 (M40S1: INC-67), v0.46.0 (M40S2: INC-68), v0.47.0 (M40S3: INC-69)

## Increments

| Increment | Scope | Shipped |
|---|---|---|
| INC-67 | Calendar: a week by posting window, posts at a set time (schema v23) | v0.45.0 |
| INC-68 | Inbox that empties, hidden senders (schema v24), History, Results | v0.46.0 |
| INC-69 | Setup: platform cards, Categories, everyday settings, one Save bar | v0.47.0 |

## Caveats carried forward

- A set time uses the idea's link then, so the idea waits longer on its other
  platforms; on a full platform other ideas may return up to a day late.
- On a narrow window the week scrolls sideways.
- *Replies to my posts* follows what each platform calls a reply; Mastodon counts
  a reply to someone else that mentions the account.
- Suggestion cards still name settings by their key.

## Artifacts retired

The Timeline and Stats tabs (`#timeline` and `#stats` open History and Results),
`GET /api/timeline`, the eight Save buttons of the Settings page.
