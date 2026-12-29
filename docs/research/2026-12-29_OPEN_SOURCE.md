# Open source that can help Darkwire

Written 2026-12-29 from a web search, for one developer who builds with AI agents and wants to pay
nothing. Licences and releases were read on GitHub that day. Nothing was installed: speed and memory are
the makers' own figures. "Verdict" is a judgement, not a fact.

## In short

1. **Keep building Darkwire.** No other publisher has this mix: nine networks, the approval rules, notes, your
   website, and working with AI off.
2. **Add small libraries, not more servers.** Every extra service needs updates, backups and memory.
3. **The five that give most for the least work** are below. The first three fit the next Telegram step.

| # | What | Gives | Licence | When |
|---|---|---|---|---|
| 1 | [trafilatura](https://github.com/adbar/trafilatura) | a link sent to the bot becomes a note with title, author and text, without AI | Apache-2.0 | with the notes workspace |
| 2 | Own rules for private data, after the pattern of [Presidio](https://github.com/data-privacy-stack/presidio) | a warning before a phone number, IBAN, ID number or client name goes public | MIT (pattern) | with the notes workspace |
| 3 | [Pillow](https://github.com/python-pillow/Pillow) | quote and link cards from your own templates | MIT-CMU | after that |
| 4 | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) or [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | voice notes in Turkish and English as text | MIT | after a test on the server |
| 5 | [GoatCounter](https://github.com/arp242/goatcounter) | which post brought readers to the website; one small program with SQLite | EUPL, changed | once posts go out |

## 1. Other publishers

| Project | Licence | Better there | Verdict |
|---|---|---|---|
| [Postiz](https://github.com/gitroomhq/postiz-app) | AGPL-3.0 | over 30 networks, public API, MCP | too heavy: PostgreSQL, Redis and Temporal, [8 GB recommended](https://docs.postiz.com/installation/system-requirements) |
| [Mixpost Lite](https://github.com/inovector/mixpost) | AGPL-3.0 | calendar | API, MCP and approvals only in the paid version |
| [TryPost](https://github.com/trypostit/trypost) | AGPL-3.0 | agents pass the same approvals as people; Turkish interface | look at its ideas |
| [BrightBean Studio](https://github.com/brightbeanxyz/brightbean-studio) | AGPL-3.0 | Python; a guest approves through a link | look at its ideas |

Hosting one of these does not spare you the networks' own approval: each wants an app of your own. Buffer does
that for X, LinkedIn and Facebook today.

**Look at ideas, do not copy their code.** Running such a program unchanged beside Darkwire is fine.

## 2. Notes, links, voice

| Need | Pick | Not now |
|---|---|---|
| Text of a web page | trafilatura. Never fetch private or internal addresses, also not after a redirect | |
| Saving from the browser | nothing yet: Telegram does it | [Karakeep](https://github.com/karakeep-app/karakeep) (AGPL) if you miss it |
| Following feeds | [feedparser](https://github.com/kurtmckee/feedparser) (BSD) | [Miniflux](https://github.com/miniflux/v2): needs PostgreSQL |
| Voice to text | Whisper *small* first: about 850 MB with whisper.cpp | bigger models: more accurate in Turkish, 2 to 4 GB |
| Names in Turkish texts | your own list of client names | Turkish models exist, with licences that need reading |

In the makers' tests Whisper *small* gets about 16 of 100 Turkish words wrong, *medium* about 10
([paper](https://arxiv.org/abs/2212.04356)). Your voice will differ: test ten of your own notes, and always show the
text for correction.

## 3. Numbers and newsletter

- **GoatCounter** counts visits to your website and reads the campaign mark in a link. [Umami](https://github.com/umami-software/umami)
  (MIT) does more and needs PostgreSQL.
- **[listmonk](https://github.com/knadh/listmonk)** (AGPL) can take a *draft* newsletter through its API, which fits the approval rule. Wait
  until readers ask.
- Keep Darkwire's own clients for the networks. The public ones are larger, and two call themselves unfinished.

## 4. Releases and testing

| Part | Pick | Why | When |
|---|---|---|---|
| One tested package for all | [GitHub's registry](https://docs.github.com/en/billing/concepts/product-billing/github-packages) and [attestations](https://docs.github.com/en/actions/concepts/security/artifact-attestations) | staging and production run the very same package | before staging |
| Your approval before production | [GitHub environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments) | agents may deploy to staging, only you to production | before staging |
| Copies of the database all the time | [Litestream](https://litestream.io/) (Apache-2.0) | back to any minute. It does not encrypt, so [restic](https://github.com/restic/restic) beside it | later |
| An alarm from outside | [Healthchecks.io](https://healthchecks.io/pricing/), 20 jobs free | a dead server cannot report itself | with the alerts in Telegram |

**For testing, useful now and free:** [Dependabot](https://docs.github.com/en/code-security/reference/supply-chain-security/supported-ecosystems-and-repositories) (updates), [zizmor](https://docs.zizmor.sh/) (safe GitHub
workflows), [Gitleaks](https://github.com/gitleaks/gitleaks) (no key ever committed), [Schemathesis](https://schemathesis.readthedocs.io/en/stable/) (finds wrong answers of the API by itself).
Name GitHub actions by their full commit number: a popular one was
[taken over in March 2026](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23).

**Skip:** Keycloak, Authentik, Logto, Kubernetes, self-hosted Sentry, Chatwoot, Zammad and the servers for feature
switches. Good programs, too heavy for one person and one small server. A setting in Darkwire is switch enough.

## Not verified

Real memory on our server; Turkish accuracy on your voice; whether Coolify keeps two apps' networks apart by itself. Terms change: read them again before building on one.
