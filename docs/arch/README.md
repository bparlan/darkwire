# Autonomedia Architecture & System Documentation

## Overview
Autonomedia is a local-first autonomous content publishing runtime built using Python 3.12, FastAPI, SQLite, and vanilla HTML/JS frontend capabilities.

## High-Level Architecture

```mermaid
graph TD
    Dashboard["Frontend & Dashboard UI<br/>(HTML/JS, Static Files)"]
    API["FastAPI Web App<br/>(src/autonomedia/web)"]
    DB[(SQLite Database<br/>Ideas & Post History)]
    AI["AI Rewrites & Planner<br/>(src/autonomedia/ai)"]
    PlatformLayer["Platform Abstraction<br/>(src/autonomedia/platforms)"]
    CLI["Async CLI & Scheduler<br/>(run_manual.py)"]
    Platforms["Social Media Platforms<br/>(Mastodon, LinkedIn, X)"]

    Dashboard -->|REST API POST /api/ideas/{id}/preview| API
    API -->|Async DB Façade| DB
    API -->|Content Rewrite| AI
    API -->|Browser Automation| PlatformLayer
    PlatformLayer -->|Publish Content| Platforms

    CLI -->|Async DB Façade| DB
    CLI -->|Trigger Post| PlatformLayer
```

## Modular System Design
1. **API & Web Layer**: `src/autonomedia/web` serves the static HTML/JS dashboard and exposes `/api/ideas/{idea_id}/preview` endpoint.
2. **Database & Storage**: SQLite behind one lock, split by table in `src/autonomedia/core/database/`; `async_*` wrappers run in a worker thread.
3. **Platform Abstraction**: Modular drivers for LinkedIn, Mastodon, and X with unified `post()` execution in `src/autonomedia/platforms`.
4. **AI Adaptation**: Content rewrites tailored per platform limits via `src/autonomedia/ai`.
5. **Execution & Scheduling**: CLI interface (`run_manual.py`) and async randomized daily scheduler (`posting_routine.py`).

## Interactive Architecture Diagram
The showcase interactive HTML architecture diagram is built, validated, and generated at:
`docs/arch/autonomedia-architecture.html`
