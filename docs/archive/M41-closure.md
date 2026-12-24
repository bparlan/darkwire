# M41 - Closure Record

**Milestone:** M41 - Notes and Questions
**Closed:** 2026-12-24
**Contract:** `docs/milestones/M41.md`
**Specs:** `docs/specs/M41S1.md`, `docs/specs/M41S2.md`, `docs/specs/M41S3.md`
**Verification:** `docs/verifications/V-M41S1-01.md`, `docs/verifications/V-M41S2-01.md`, `docs/verifications/V-M41S3-01.md`
**Shipped:** v0.48.0 (M41S1), v0.50.0 (M41S2), v0.51.0 (M41S3)

## Increments

| Slice | Scope | Shipped |
|---|---|---|
| M41S1 | Private notes that become ideas (schema v25) | v0.48.0 |
| M41S2 | One question a day, answered into a note (schema v26) | v0.50.0 |
| M41S3 | One follow-up, questions from reactions, only what you said, the posts' language (schema v27) | v0.51.0 |

## Turkish test

Ten made-up answers (not the operator's), short text for Mastodon and Bluesky, through the
gateway's `auto` model on 2026-12-24.

- **Posts in Turkish:** all ten written in 0 to 2 seconds, nothing added. The model kept the
  answers word for word: they already fitted.
- **Posts in English, first try:** three came back untranslated, two failed. The prompt was
  changed and code now checks the language.
- **After that:** in 100 seconds five were written, all in English, one failed and four had
  not finished. A slow free reasoning model did most of them. Two of the texts seen in both
  runs changed the meaning ("I started writing before the product arrived").

So Turkish posts from Turkish answers are fine; English ones must be read closely.

## Caveats carried forward

- The check finds invented numbers, links and brands, not other invented claims, and
  not a wrong translation.
- A number word in a language other than English or Turkish is not read.
- Reaction questions need five measured posts on a platform to compare with, and only
  posts made by Darkwire count.
- Campaign questions need a campaign: ideas that are not joined are never asked about.
- The stop-or-go check after three weeks of use is in the plan, §5.
