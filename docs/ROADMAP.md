# AUTONOMEDIA - ROADMAP.md

## Vision

Autonomedia aims to be the premier local-first autonomous publishing runtime, empowering solo creators and small teams to reliably distribute their content across multiple social platforms. It prioritizes user control, inspectability, and intelligent automation, acting as a personal media assistant.

## Core Principles

- **Local-First:** User retains full control over data and execution.
- **Modular & Extensible:** Designed for easy integration of new platforms, AI models, and agents.
- **Inspectable Runtime:** Transparency in operations, logging, and decision-making.
- **Reliable Automation:** Consistent and on-schedule content distribution.
- **Human-Centric Design:** Intuitive interfaces and workflows.

## Phased Evolution

### Milestone 0: Foundation & Core Idea Scheduling (MVP)
* **Goal:** Enable a solo developer to define an "Idea" and have it automatically rewritten and published on schedule to a single platform (Mastodon).
* **Status:** Completed

### Milestone 1: Multi-Platform Expansion & Authentication
* **Goal:** Extend publishing capabilities to other platforms (LinkedIn, X, Mastodon) and handle secure platform authentication.
* **Status:** Completed (v0.8.0 / M15)

### Milestone 2: Advanced AI & Content Control
* **Goal:** Enhance AI capabilities for content generation, rewriting presets, and content validation.
* **Status:** Completed / Stabilized

### Milestone 3: Analytics, Monitoring & Refinement
* **Goal:** Provide insights into content performance, system health monitoring, and error handling.
* **Status:** Completed / Stabilized

### Milestone 4: Stabilization, Registry Cleanup & Integration
* **Goal:** Normalize project structure, enforce 3-layer registry patterns, and unify entry points.
* **Status:** MVP shipped as v0.9.0 (INC-01..INC-17); v0.10.0 removed the publish path (INC-18, M18S1); v0.11.0 adds the session plane, contents matrix and rail (INC-19, M18S2); v0.12.0 restores a bounded, operator-triggered Mastodon publish (M19, closed - `docs/archive/M19-closure.md`); v0.16.0 closes the brand ledger and per-platform handle rendering (M24, closed - `docs/archive/M24-closure.md`); v0.17.0 adds the per-idea repeat policy and lifetime window (M25, closed - `docs/archive/M25-closure.md`). Historical record: `_archive/2026-12-16_P0.5/plans/autonomedia-mvp-plan-v2.md`; current plan: `plans/autonomedia-mvp-plan-v4.md` (M20–M23) with `docs/specs/M24S1.md` covering M24.

## Next: Agents, onboarding and one action layer (agreed 2026-12-20)

Plan: `plans/2026-12-20_AGENTS_AND_ONBOARDING_PLAN.md`.

- **M26** action layer, JSON CLI and agent guide (closed 2026-12-20, v0.18.0).
- **M27** local MCP server over the same actions (closed 2026-12-20, v0.19.0).
- **M28** shared connect flow for dashboard and CLI: sign in without typing keys (closed 2026-12-20; v0.20.0 Lens, Farcaster, Mastodon; v0.21.0 Threads, Bluesky OAuth, Nostr remote signer).
- **M29** quiet onboarding: observe the operator's own accounts (90 days), ask with suggestion cards, evolve weekly (closed 2026-12-20; v0.22.0 M29S1 Mastodon and Bluesky history, window and brand cards, Suggestions tab; v0.23.0 M29S2 setup quest line, quests, read-only scorecard; v0.24.0 M29S3 four more history readers, rewrite notes, streak, recap).
- **M29** also brings the setup quest line, capability unlocks and agent quests (plan §9).
- **M30** chat panel that proposes actions the operator confirms (AI policy amended 2026-12-20) (closed 2026-12-20; v0.25.0).
- **M31** confidence spectrum: auto-approve earned per scope from a measured track record, offered to the operator, demoted automatically (closed 2026-12-20; v0.26.0 M31S1 bands as settings, Familiar and Trusted unlocks, band events; v0.27.0 M31S2 Delegated with veto window and automatic demotion).
- **M32** images: attach one image per idea, stripped storage, fit per platform, alt text required (closed 2026-12-20; v0.28.0 M32S1 back end; v0.29.0 M32S2 dashboard; plan `plans/2026-12-20_IMAGES_PLAN.md`; next M33 native upload, M34 Blossom).
- **M33** images on Mastodon, Bluesky and Lens: native upload with alt text before the post; a failed upload posts nothing (closed 2026-12-20; v0.30.0 M33S1; next M34 Blossom).
- **M34** images through Blossom: Nostr, Farcaster, Threads, and X, LinkedIn and Facebook through Buffer (closed 2026-12-20; v0.31.0 M34S1; v0.32.0 M34S2; closes the images plan).
- **M35** frequency by category, set in New idea and Edit idea (closed 2026-12-22; v0.35.0; first phase of `plans/2026-12-22_UX_PLAN.md`, next M36 review one idea at a time).
- **M36** review one idea at a time, fewer drafts, refresh just in time (closed 2026-12-23; v0.36.0 M36S1 the review screen with undo; v0.37.0 M36S2 two texts per idea; v0.38.0 M36S3 the refresh).
- **M37** five pages and Today (closed 2026-12-23; v0.39.0 M37S1 the menu, addresses, Today and the left panel; v0.40.0 M37S2 one mode switch, undo notes).
- **M38** campaigns and Library (closed 2026-12-23; v0.41.0 M38S1 campaigns, turns and spread; v0.42.0 M38S2 the Library, campaign pages, bulk change).
- **M39** quick box, command box, chat drawer (closed 2026-12-23; v0.43.0 M39S1 the quick box, drafts in the background; v0.44.0 M39S2 the command box and the chat drawer).
- **M40** Calendar, Inbox, Setup (closed 2026-12-24; v0.45.0 M40S1 the week with movable posts; v0.46.0 M40S2 Inbox, History and Results; v0.47.0 M40S3 Setup).
- **M41** notes and questions (closed 2026-12-24; v0.48.0 M41S1 notes; v0.50.0 M41S2 one question a day; v0.51.0 M41S3 follow-up, reactions, only what you said). Plan: `plans/2026-12-23_QUESTIONS_AND_SERVER_PLAN.md`.
- **M42** share site posts (closed 2026-12-25; v0.52.0 M42S1 the website's posts in the Library; v0.53.0 M42S2 share a post). Plan: `plans/2026-12-24_SITE_AND_ARTICLES_PLAN.md`.
- **M43** articles (active; v0.54.0 M43S1 write, import, export, preview, versions; v0.55.0 M43S2 checks, approval, rehearsal; v0.56.0 M43S3 publish through GitHub). Next: M43S4 share after publishing. Plan: `plans/2026-12-24_SITE_AND_ARTICLES_PLAN.md`.
- **M45** Telegram (active; v0.58.0 M45S1 what you send to your bot becomes a note). v0.60.0 M45S2 search and tags for notes. Next: M45S4 on a yes. Spec: `docs/milestones/M45.md`.
- **M44** a home on a server (active; v0.57.0 M44S1 a closed container, live stays behind). Next: M44S2 the move. Plan: `plans/2026-12-23_QUESTIONS_AND_SERVER_PLAN.md`.
- **M46** the preview (v0.58.2): `just preview` runs the real program with sample data and a pretend world.
- **M47** even days (v0.59.0; M47S1 an idea covers its whole interval and ideas share the days, M47S2 one-shot ideas over a week or right away).
- **M48** explain everything (active; v0.60.0 M48S1 the help bar on Today and Review; v0.62.0 M48S2 the other pages, M48S4 fast writing). Next: M48S3 on a yes. Spec: `docs/milestones/M48.md`.
- **Roadmap:** HTTP API with scoped tokens, then an optional UTCP manual.

## What comes next

In this order; each step starts on the operator's yes.

| Order | Step | Where |
|---|---|---|
| 1 | The daily question in Telegram, then approving texts there by button | M45S4, M45S5 |
| 2 | *Try it*: one idea with the old and a changed audience side by side | M49S2 |
| 3 | OpenRouter in place of the free gateway, before others use ownwire | M44 |
| later | Notes: merge, split and the look for private data | M45S2 |

Done: live since 2026-12-30, first posts out on 2026-12-31 (M44S2); warnings for cut-off and repeated texts (v0.64.0);
audiences (v0.65.0); a fast Calendar, more texts per idea and calmer pages (v0.66.0, M50).

Taken off on 2027-01-01, on the operator's wish: translated twins (several texts under one idea do it), and *Share this post* in ownwire (share buttons
belong on the website; ownwire already shares site posts to the operator's own accounts).

## Older ideas

| Epic | Now |
|---|---|
| Multi-tenant account isolation, roles | not in this program: one copy is for one person |
| Agent-to-agent collaboration | MCP first; agents may read, draft and suggest, never approve or publish |
| Voice and multi-modal | M45S6 for voice notes; audio posts stay an idea |
| Extensible plugins | an idea; the platform list is already replaceable in code |
| Social trend awareness | exists as Topics, started by the operator; following feeds is an idea |

## Rules that keep doors open

One person per copy. Every change is an action with a right, and a new caller starts with none. Outside agents never post. What comes
from outside is data. No foreign AGPL code inside.
