# Workbench Redesign Proposal

Status: phase 1 implemented (foundation and shell); the high-severity phase 2–3
surfaces (queue table, row actions, dialogs, Contents/Brands/Platforms/Scheduler
views) are implemented; bulk selection and phase 4 module hardening are pending
Date: 2026-12-14 (updated 2026-12-16)
Scope: `frontend/public/index.html`, `frontend/static/app.js`, frontend CSS, Playwright selectors
Constraint: no framework, no bundler, no external CDN, no backend rewrite

---

## 1. Design read

**Reading this as:** an operator console for a solo publisher, with a dense terminal language, leaning toward WebTUI primitives + Gruvbox Dark Medium, native CSS, and native ES modules.

The interface is not a marketing page. It is a control surface where the operator
answers four questions, in this order:

1. What needs a decision?
2. What is the current draft, per platform?
3. What is blocked, and why?
4. What is the next safe action?

The dials are therefore:

| Dial | Value | Reason |
|---|---:|---|
| `DESIGN_VARIANCE` | 3 | The operator needs predictable geometry, not expressive asymmetry |
| `MOTION_INTENSITY` | 1 | Motion is limited to 120 ms state feedback; no ambient movement |
| `VISUAL_DENSITY` | 8 | 28 ideas and 136 drafts must be reviewable without paging theatre |

This is a **redesign-overhaul** of layout and interaction, but not of the runtime
model. The deltas are additive in behavior and, where possible, preserve existing
API contracts and role/name selectors.

---

## 2. What exists now

### 2.1 Runtime snapshot at audit time

Measured from the repository and the local SQLite database on 2026-12-14:

| Fact | Value | Design consequence |
|---|---:|---|
| Ideas | 28 | The queue is small enough to show by default |
| Ideas needing review | 28 | Review is the primary work state, not an edge case |
| Per-platform drafts | 136 | Draft inspection, not idea creation, is the dominant workload |
| Drafts per platform | 28 Bluesky, 12 Facebook Pages, 12 LinkedIn, 28 Mastodon, 28 Threads, 28 X | Coverage is visibly uneven; `4/4` must be explained, not inferred |
| Approved / ready | 0 | The empty scheduler is a valid state, not an error |
| Brands | 0 | Brand setup is a real first-run task, not a hidden side page |
| Post history | 0 | No evidence of publishing; do not imply it has happened |
| Connection rows | 6 | All declared platforms are present |
| Derived sessions | 5 expired, 1 uninitialized, 0 live | The UI must show freshness and a check action |
| Scheduler | `off` | The default is safe; the mode must be globally visible |
| Publishing | disabled | The flag must be globally visible |

The stored `connections.status` column is green/stale for five platforms while the
derived session state is expired. The UI must never echo the stored column as if
it were live. It already derives status correctly; the redesign should make the
age and the re-check action explicit.

### 2.2 Shell inventory

| File | Size | Observation |
|---|---:|---|
| `frontend/public/index.html` | 814 lines | 483 lines of inline CSS; no external stylesheet; no build |
| `frontend/static/app.js` | 1,794 lines | View renderers, filters, dialogs, polling, and API calls in one file |
| `frontend/static/app.js` polling | 4 GETs / 30 s | Health, connections, schedule, ideas surface |
| Idea rows | 136 drafts / 28 ideas | ~4.9 drafts per idea; four platforms have 28 drafts, while Facebook Pages and LinkedIn have 12 each |
| Rail | 240 px fixed | Contains brand, platform status list, nav, and actions |
| Main content | `height: 100vh` + `overflow-y: auto` | Nested scroll: main viewport plus table wrapper; content below the fold is easy to miss |
| Draft body cap | `42rem` | Produces a very tall row and horizontal scroll in the contents table |

### 2.3 Audit findings

| # | Finding | Evidence | Consequence | Decision |
|---:|---|---|---|---|
| 1 | The queue is below the creation form | Create panel, preview panel, then Ideas table | The first screen answers "create", not "review" | Move creation to a modal; Ideas becomes the landing view |
| 2 | A dry-run preview requires a pasted UUID | Separate "Preview Drafts" form | Duplicates row identity and adds a clipboard step | Remove it; expose preview from the selected idea row |
| 3 | `innerHTML` rebuilds the queue every 30 s | `app.js` renderers replace `tbody` | Focus, selection, and scroll position are lost while editing | Patch rows by id; preserve focus and scroll; pause refresh while a field has focus |
| 4 | The rail duplicates platform state | Rail platform list and Platforms cards | Two sources of the same truth | Remove the per-platform list from the rail; keep one summary and a link |
| 5 | Status color contrast is weak and inconsistent | `.chip.failed` uses `--error` #ef4444 on `--surface` #1e293b (3.3:1); dots are 8 px | Small text fails AA, and hue carries too much of the state | `--error-text` for prose, 12 px minimum, symbol + word; color redundant |
| 6 | Destructive actions use native dialogs | `alert()` and `window.confirm()` | Blocks rendering; no inline recovery; inconsistent focus and copy | Native `<dialog>` with explicit copy and focus return |
| 7 | The contents table is too wide | 10 columns, 42 rem body, sticky action column | Horizontal scrolling at the exact width used for review | Table + expandable evidence row; body is never a cell |
| 8 | The visual language is a dark admin template | Slate/navy palette, rounded cards, 999 px pills | It reads as a generic dashboard, not a local terminal | Gruvbox + WebTUI, square borders, no pills |
| 9 | The mobile rail is an untrapped drawer | 768 px media query; rail shown with `body.nav-open`, no focus trap | Keyboard and screen-reader users can tab behind it | Rail becomes a top bar with horizontally scrolling tabs on narrow screens |
| 10 | Operational blockers are buried | Scheduler mode and `PUBLISH_ENABLED` are on the Scheduler page | The operator can approve without seeing that nothing will publish | Runtime mode, publish flag, sessions, review and approved counts in the rail nav |
| 11 | Brand setup is a table with an `alert()` for errors | 0 brands; add form uses `prompt`-like flow | First-run setup looks broken | Empty state explains `{{brand:key}}`; add/edit in a dialog |
| 12 | Refresh volume is disproportionate | 4 requests / 30 s; ≈80 KB / poll; ≈9.6 MB / h | Wasted work and flicker for a local app | Event-driven refresh; 60 s health cadence; no polling while editing |

The rebuild cost is not just network: 136 draft rows are re-created in a 30-second
cycle, roughly **16,320 row reconstructions per hour**, even when the operator is
reading or typing.

---

## 3. Decision

### 3.1 Framework/library comparison

| Candidate | Size (raw / gzip) | Build | JS runtime | Fit for this console | Verdict |
|---|---:|---|---|---|---|
| **WebTUI + Gruvbox theme** | 40.0 KB + 6.8 KB / 6.2 KB + 1.1 KB | None | None | Terminal primitives, native elements, themeable CSS vars, no layout lock-in | **Adopt**, curated |
| DaisyUI | 52 KB / 16.9 KB | Tailwind required for the normal install; CDN otherwise | None | Polished but generic component library; large theme catalog; not a terminal language | Reject |
| Pico CSS | 83 KB / 19.7 KB | None | None | Semantic and tiny markup, but the visual result is a clean document, not an operator console | Reject |
| Terminal.css | 25.8 KB / 4.7 KB | None | None | Excellent terminal basis, fewer primitives (dialog, table, badge, utility coverage) | Keep as fallback |
| Custom CSS only | 25 KB+ | None | None | Full control, but recreates focus, dialog, table, and form primitives by hand | Reject |
| React + component library | n/a | Required | Yes | Contradicts the no-framework, no-build constraint; far more surface | Reject |

WebTUI is a CSS library, not a complete design system. We still own tokens,
layout, interaction, and accessibility. That is the correct amount of dependency
for a 2,600-line frontend.

**Vendoring rules**

- Vendor `@webtui/css@0.1.10` and `@webtui/theme-gruvbox@0.0.3` under
  `frontend/static/vendor/webtui/`; both are MIT.
- Include the upstream `LICENSE` and a provenance note: package name, version,
  tarball URL, SHA-256, retrieval date.
- No CDN and no runtime npm install. `uv run python -m src.autonomedia.web.main`
  must remain sufficient to run the UI.
- Curate components, not the whole package. Load only:
  `base.css`, `components/typography.css`, `components/button.css`,
  `components/input.css`, `components/textarea.css`, `components/table.css`,
  `components/badge.css`, `components/dialog.css`, `components/checkbox.css`,
  `components/radio.css`, `components/switch.css`, `components/separator.css`,
  `utils/box.css`, plus `theme-gruvbox/gruvbox-dark-medium.css`.
- Keep the theme import before app CSS. Use cascade layers:
  `@layer base, components, utilities, app;`. App overrides land in `app`.
- Apply `data-webtui-theme="gruvbox-dark-medium"` to `<html>` and set
  `color-scheme: dark`.

### 3.2 What we reject

- **No Tailwind, no DaisyUI, no build step.** A build would add a `package.json`,
  lockfile, and CI path for a static asset pipeline that does not currently exist.
- **No React/Vue/Svelte.** The application is five views over a small JSON API.
- **No generic card grid.** Cards are reserved for platform identity, not for
  every idea or draft.
- **No decorative gradients, glass, or motion loops.** This is an operator tool.

### 3.3 Architecture target

```text
frontend/
  public/index.html              # shell only: rail with runtime status, <main>, dialogs
  static/
    app.css                      # tokens, layout, page views, responsive
    js/
      api.js                     # fetch + error normalization
      dom.js                     # el(), text(), focus helpers, dialog controller
      store.js                   # current view + filter + selection state
      views/
        ideas.js
        contents.js
        brands.js
        platforms.js
        scheduler.js
      app.js                     # boot + nav + polling + event delegation
    vendor/webtui/               # pinned CSS + licenses
```

Native ES modules, `<script type="module">`, no bundler. Splitting is a later
phase; the visual foundation can land before the module move. Do not keep a
second copy of any view in the legacy file after a module is extracted.

---

## 4. Design system

### 4.1 Tokens

Use Gruvbox Dark Medium as the base, with a small app layer for semantics.

| Token | Value | Use | Contrast check |
|---|---|---|---:|
| `--bg0` | `#282828` | Page, inputs | — |
| `--bg1` | `#3c3836` | Panels, table headers | — |
| `--bg2` | `#504945` | Hover / selected surface | Never body text |
| `--fg` | `#ebdbb2` | Primary text | 10.75:1 on bg0; 8.45:1 on bg1 |
| `--muted` | `#bdae93` | Secondary text | 5.32:1 on bg1 |
| `--dim` | `#a89984` | Non-essential metadata | 5.30:1 on bg0; do not use on bg1 |
| `--border` | `#665c54` | Table/panel rules | — |
| `--border-strong` | `#7c6f64` | Focus-adjacent/selected border | — |
| `--accent` | `#fe8019` | Primary action, focus ring | 5.84:1 on bg0 |
| `--success` | `#b8bb26` | Live/approved/eligible | 7.14:1 on bg0 |
| `--warning` | `#fabd2f` | Expired/review/attention | 8.69:1 on bg0 |
| `--error` | `#fb4934` | Error border/fill only | 4.29:1 on bg0, 3.37:1 on bg1 |
| `--error-text` | `#ff9b8f` | Error text | 7.26:1 on bg0; 5.71:1 on bg1 |
| `--info` | `#8ec07c` | Neutral info | 7.01:1 on bg0 |
| `--radius` | `0` | Terminal geometry | — |

Rules:

- Red `#fb4934` is **not** body text on `--bg1`. Use `--error-text` for prose.
- Error badges may use `--error` fill with `#1d2021` text (4.77:1).
- `--dim` is only for non-essential metadata on `--bg0`; never for form labels.
- Never use color alone. Every status has an icon/symbol and a word.

### 4.2 Typography

- Family: `ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace`.
  No external font. This is a stable, local-first choice and matches the terminal brief.
- Base: 14 px / 1.45 for density; 16 px for long-form draft bodies.
- Scale: 11 (label), 12 (meta), 13 (table), 14 (body), 20 (page title), 24 (empty-state title).
- Labels: 11 px, uppercase, `letter-spacing: .08em`, `--muted`.
- Numeric data: `font-variant-numeric: tabular-nums`.
- `overflow-wrap: anywhere` for user content; `word-break: normal` otherwise.
  Only ids, tokens, and hashes may use `word-break: break-all`.
- No display font. A console does not need a second voice.

### 4.3 Spacing, borders, density

- Spacing scale: 4, 8, 12, 16, 24, 32, 48 px.
- Grid: 8 px baseline; all component heights are multiples of 4.
- Borders: 1 px `--border`; 2 px `--accent` focus; 2 px `--border-strong` selected.
- No shadows except the modal backdrop; depth is expressed by surface and rule.
- Table row height: 40 px desktop, 48 px mobile; row detail is a full-width
  detail row, not a cell in the data columns.
- Buttons/inputs: 36 px desktop, 44 px touch targets on mobile.
- Page gutters: 24 px desktop, 16 px mobile.
- Max content width: none on the table surface; cap readable prose at 72 ch.

### 4.4 Focus and accessibility

Non-negotiable:

- Skip link to `#main`.
- One `h1` per page; `main` is focusable via `tabindex="-1"`.
- `:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }`
  on every interactive element, including table row toggles and nav tabs.
  Override WebTUI's `outline: none`.
- `aria-current="page"` on nav; `aria-expanded` + `aria-controls` on row toggles.
- Native `<dialog>` for create, edit, connect, and confirm. `showModal()` gives
  focus containment; return focus to the invoking control; Escape closes.
- `role="status"` live region for async results. Do not use `alert()` for routine
  validation; use inline messages and focus the first invalid field.
- `prefers-reduced-motion: reduce` removes transitions.
- Table headers use `scope="col"`; row detail remains associated with its row.
- Do not disable a control without adjacent text explaining why.

### 4.5 Motion

- 120 ms `opacity`/`transform` only for dialog entry and row detail.
- No infinite animation, no pulsing status dots, no skeleton shimmer.
- Loading is a text state: `reading…`, `checking…`, `saving…`.
- Status changes update in place; no full-page flash.

---

## 5. Information architecture

### 5.1 Shell

Desktop ≥1024 px:

```text
┌───────────────────┬───────────────────────────────────────────────────────────────┐
│ Autonomedia       │ Ideas                                          [ New idea ]   │
│ CONTROL DASHBOARD │ Review queue · 28 ideas · 136 drafts                          │
│                   │ [ search… ] [ status ▾ ] [ platform ▾ ] [ batch… ] [ apply ]  │
│ WORKSPACE         │ ┌─────────────────────────────────────────────────────────┐   │
│ Ideas        28   │ │ IDEA               COVER DRAFTS STATE  UPDATED          │   │
│ Contents      0   │ │ › AI agents in…     4/4   4/4  review  2h               │   │
│ Brands            │ │ › Local-first…      3/4   3/4  review  2h               │   │
│ Platforms   0/6   │ │ › …                                                     │   │
│ Scheduler         │ └─────────────────────────────────────────────────────────┘   │
│         OFF · OFF │                                                               │
│                   │                                                               │
│                   │                                                               │
│ developed by      │                                                               │
│ @bparlan          │                                                               │
│ VERSION    0.16.0 │                                                               │
└───────────────────┴───────────────────────────────────────────────────────────────┘
```

- Rail: 224 px, fixed. Brand at top, one `WORKSPACE` navigation group, credit and
  version at the bottom. No per-platform account list; that belongs to Platforms.
- Runtime status lives in the nav rows, not in a separate strip:
  - `Ideas 28` → review queue (`status=needs_review`)
  - `Contents 0` → approved drafts
  - `Platforms 0/6` → sessions connected / total
  - `Scheduler OFF · OFF` → mode · publish flag
  Each row is one button. The visible metric is its accessible description, so
  the button name stays the destination label.
- Main: single scroll container (`height: 100dvh` on the shell, main scrolls).
  No nested page scroll except table wrappers and draft bodies.
- The nav metrics are the only global duplication of page state; they are
  deliberate and compact.

Proportion rules:

- At 1440×900: 224 px rail + 1216 px main, 24 px gutters, 40 px table rows. The
  queue should show roughly 16 rows below the page header and toolbar, not 3.
- One flexible column per table (Idea); state, updated, and actions are fixed
  utility columns. Equal-width column sets are forbidden.
- Prose caps at 72 ch; the table uses the available width. Do not put a
  `max-width` on the work area.

Mobile <900 px:

- Rail opens as a 320 px overlay drawer behind a `Menu` toggle.
- Runtime metrics remain in the drawer's nav rows; the footer stays at the
  bottom. There is no separate status strip to collide with the app bar.

### 5.2 Ideas — the landing and queue

Purpose: decide what to review, then act on one idea.

- Header: `Ideas`, `28 need review · 136 drafts · 0 approved`.
- Primary action: `New idea` opens a dialog. Creation is not a permanent panel.
- Toolbar: search, status, platform, batch, `Apply`. One row at desktop; wraps at
  mobile. Selects update on `change`; search submits on `Enter` or `Apply`; a
  batch selection requires `Apply`. Do not fire a request per keystroke.
- Default filter: `status=needs_review`, sorted by `updated_at` descending.
- Table columns:
  1. disclosure toggle
  2. Idea (topic, type, short id)
  3. Platforms coverage (`3/4` + platform marks)
  4. Drafts (`4/4`, warnings)
  5. State (symbol + word)
  6. Updated (relative, absolute on hover/title)
  7. Actions (one primary per row)
- Row detail: **one open at a time**, to keep the queue scannable.
  - Source/base content, read-only.
  - Per-platform draft cards: platform, spec id, status, chars/limit, warning count.
  - `Approve latest drafts` (bulk, with a confirm dialog that names skipped
    operator-edited rows).
  - `Generate drafts` for the selected platforms. This uses the existing preview
    endpoint and persists the first draft through `ensure_draft`.
  - `Edit` opens the draft editor dialog; saving creates a new spec row.
  - `Compose check` (secondary; uses the existing endpoint) is deferred to phase 3.
- Empty state: "No ideas in this state. Create one or clear the filter."
- After create: close dialog, reload the queue, open the new row, focus the row
  toggle. No toast-only confirmation.

**Why not keep the inline create panel?** It consumes the first viewport for a
task that happens 28 times less often than review. The style guide's "create stays
visible" is satisfied by a primary button and a keyboard shortcut (`n`), not by a
permanent form.

### 5.3 Contents

Purpose: inspect and repair one draft without scanning a spreadsheet.

- Header: `Contents`, counts, `Refresh`.
- Toolbar: search, platform, status, `latest only`.
- Table: Idea, Platform, Spec, Status, Chars, Warnings, Updated.
- Expanded row:
  - Full body at 72 ch with a character budget (`chars / limit`).
  - Warning list with token names.
  - `Edit` (dialog), `Approve`, `Pause`/`Resume`, `Versions`, `Re-render`.
  - Version list is a nested table, not a second page.
- No 42 rem body cell. The body never participates in horizontal table width.
- The row's primary action opens the expanded `Review` detail; approve/pause
  live there.

### 5.4 Brands

Purpose: make brand-token resolution visible before drafting.

- Header: `Brands`, count, `Add brand`.
- Matrix table: brand, `{{token}}`, one column per platform handle, freshness,
  actions.
- Handles are inline-editable via dialog, not a bare `prompt`.
- Archived rows are hidden by default; a checkbox shows them.
- Empty state:
  - What a brand token is: `{{brand:key}}`.
  - Why it matters: unresolved tokens stay visible and produce warnings.
  - `Add first brand` primary action.
- No card grid; a ledger is naturally a table.

### 5.5 Platforms

Purpose: connect and verify sessions, not display a second nav.

- Header: `Platforms`, `0/6 live`, `Check all`.
- Six cards, sorted connectable first. Each card:
  - Platform label + status symbol + status word.
  - Derived handle and `verified_at` age (`verified 2d ago`).
  - `Connect` / `Reconnect` primary, `Refresh` secondary, `Remove` in a confirm
    dialog. No overflow menu needed for three actions.
  - Planned platforms are visibly non-operable; no disabled button without reason.
- `Check all` calls `POST /api/connections/health`; it is explicit because it
  probes live sessions and can take seconds.
- The global strip links here; the rail does not list individual platforms.

### 5.6 Scheduler

Purpose: prove the gates and the next action.

- Top row: mode switch `[off | dry | live]`, `PUBLISH_ENABLED`, halt state,
  `next due`, approved count.
- Mode changes:
  - `off`/`dry`: immediate, inline status.
  - `live`: confirm dialog that names the publish flag and platform scope.
- Halt: `Halt publishing` with optional reason; clear halt is a separate,
  confirmed action.
- Queue table: Idea, Platform, Gate, Next due, Draft, Actions.
  - `Gate` is the first blocking reason plus a `+N` count; expanded row lists all
    reasons.
  - Draft is a one-line excerpt; full body in expanded detail.
  - No 9-column table with a 32 rem draft column.
- Empty state: "No approved content. Approve a draft on Contents first." Do not
  render an empty table with headers only.

---

## 6. Interaction contracts

### 6.1 Create idea

```text
[ New idea ] → <dialog>
  Topic            [________________________]
  Base content     [________________________]
                   [________________________]
  Platforms        [x] Mastodon  [x] LinkedIn  [x] X …
                   (inline validation: at least one)
  [ Cancel ]                         [ Create idea ]
```

- `Create idea` calls `POST /api/ideas`, closes, reloads, expands the created row.
- No model call on create. `Generate drafts` is an explicit second action; this
  avoids surprising cost/latency and keeps draft creation auditable.
- Validation is inline. Never `alert("Please enter topic and content")`.
- The dialog remembers nothing across opens except the last platform selection
  in memory; no localStorage.

### 6.2 Row detail

- Toggle is a real `<button>` in the first cell with `aria-expanded`.
- `Enter`/`Space` toggles; `Esc` closes the open detail and returns focus.
- Opening a second row closes the first. The URL does not change.
- Filters and page state remain when the detail opens.
- The detail is rendered as a `<tr>` with one cell spanning the table; it is not
  a floating panel. This keeps table semantics and mobile flow.
- If a refresh arrives while detail is open, patch only the changed cells. Do not
  destroy the open detail, its scroll, or its editor.

### 6.3 Polling and focus

- On boot: load health, connections, current view.
- Replace the 30-second full-surface refresh with:
  - 60 s health/connections refresh, only when the document is visible;
  - event-driven refresh after create/approve/edit/pause/mode change;
  - no ideas/drafts polling while any `input`, `textarea`, `select`, or dialog
    has focus;
  - a visible `Refresh` button on each view, always available.
- `refreshIdeaSurface` should not be called on every 30 s tick. The queue changes
  only when the operator or scheduler acts; the rail status can update health
  without rebuilding rows.
- If the view is hidden, cancel timers and reload on `visibilitychange`.

### 6.4 Dialogs, errors, empty states

- One shared dialog controller: title, body, actions, initial focus, return focus.
- Confirmations name the object and effect:
  - `Remove mastodon? The browser profile and session.json will be deleted.`
  - `Approve 12 drafts? 2 operator-edited drafts will be skipped.`
  - `Set scheduler to live? Publishing is still disabled by PUBLISH_ENABLED.`
- Errors are inline in the dialog or as a `role="status"` line near the action.
- Success is not a modal. Update the row/status and announce via live region.
- Empty states always include the next action, not just a negative statement.

### 6.5 Keyboard

| Key | Action |
|---|---|
| `n` | New idea (when not typing) |
| `/` | Focus search |
| `j` / `k` | Move selection in the queue |
| `Enter` | Open selected row detail |
| `Esc` | Close detail/dialog |
| `g i`, `g c`, `g b`, `g p`, `g s` | Go to Ideas/Contents/Brands/Platforms/Scheduler |

Only implement shortcuts that do not conflict with browser or assistive
technology. Document them in the UI footer or a help dialog; no hidden magic.

---

## 7. API and data integration

No new endpoint is needed for the visual redesign.

| Surface | Source | Notes |
|---|---|---|
| Rail status | `GET /api/health`, `GET /api/connections`, `GET /api/ideas?limit=500`, `GET /api/schedule?probe=false` | Four calls on boot; derive counts client-side. Cap at 500 and show `500+` if needed |
| Ideas queue | `GET /api/ideas?status=…&q=…&platform=…&batch=…&limit=…` | Rows already include latest contents and posts |
| Create | `POST /api/ideas` | Returns the created idea id |
| Generate/preview | `POST /api/ideas/{id}/preview` | Returns the per-platform rewrite and persists the first draft via `ensure_draft`; do not label it "dry run only" if it stores |
| Bulk approve | `POST /api/ideas/{id}/approve-drafts` | Response names skipped operator-edited rows |
| Contents | `GET /api/contents?latest_only=…&q=…&platform=…&status=…` | `_decorate` supplies `chars`, `limit`, `warnings` |
| Edit draft | `PUT /api/contents/{idea_id}/{platform}` | Creates a new spec row; revokes approval by design |
| Approve/pause | `POST /api/contents/{id}/approve`, `/pause`, `/resume` | Keep action names exact |
| Versions | `GET /api/contents/{id}/versions` | Nested table in expanded detail |
| Brands | `GET/POST /api/brands`, `PATCH/DELETE /api/brands/{id}` | Avoid `prompt()` |
| Platforms | `GET /api/connections`, `POST /api/connections/health`, `POST /api/connections/{platform}/connect`, `POST /api/connections/{platform}/refresh`, `DELETE …` | Show derived status and age |
| Scheduler | `GET /api/schedule?probe=false`, `POST /api/schedule/mode`, `/halt`, `/clear-halt` | `rows` can be empty; that is a valid state |
| Publish | `POST /api/contents/{id}/publish`, `/retry` | Existing API, but no UI in this proposal; adding it changes the safety surface and needs a separate decision |

Important data detail: `GET /api/contents` has no `status` column in the SQLite
table; the status used by the UI is derived from approval/pause/post state. The
redesign must use the server-decorated fields, not invent a DB column.

Important wording detail: the preview endpoint persists the first draft. The
current UI calls it a "dry-run preview"; that is false. Rename the action to
`Generate drafts` (or `Prepare drafts`) and explain that it stores the first
draft. A true preview can remain an internal endpoint concept only if it stops
writing; otherwise the label must change.

---

## 8. Implementation plan

### Phase 0 — Freeze the contract

- Capture the current Playwright role/name selectors.
- Decide which names change intentionally; update tests in the same phase.
- Keep all five nav labels (`Ideas`, `Contents`, `Brands`, `Platforms`, `Scheduler`).
- Record the current API response shapes used by the UI.

### Phase 1 — Foundation and shell

- Vendor WebTUI + Gruvbox with license/provenance.
- Add `app.css`, tokens, focus contract, dialog controller, rail status.
- Replace the 483-line inline style block with `<link>` tags.
- Keep the existing section order temporarily, but make the rail a single nav.
- Verify: keyboard-only traversal, 200% zoom, 1440×900 and 390×844.

### Phase 2 — Ideas and create flow

- Move create to `<dialog>`; delete the inline create and UUID preview panels.
- Implement queue-led table, expandable evidence row, bulk approve, generate
  drafts, and the post-create focus path.
- Preserve existing API calls and role names where possible.
- Verify: 28-row queue at 1440×900, one open detail, keyboard-only create and
  approve, no focus loss on refresh.

### Phase 3 — Remaining views

- Contents table + detail/editor.
- Brands matrix + add/edit dialog.
- Platforms cards + check all + confirm remove.
- Scheduler gate strip + queue explanation.
- Optionally expose `Compose check` and `Publish` only with explicit operator
  confirmation; do not bundle them into the visual phase.

### Phase 4 — Render and module hardening

- Extract `api.js`, `dom.js`, and view modules; keep `app.js` as boot/nav only.
- Replace row `innerHTML` with keyed patching or targeted updates.
- Reduce polling to health/connections at 60 s; remove the 30 s queue rebuild.
- Verify: no stale focus, no duplicate listeners, no double requests on nav.

Do not run phases 1–4 as one commit. Each phase should be independently
reviewable and testable. Do not delete the old path before the new path is green.

---

## 9. Test plan

The current e2e suite is the behavior contract; it is not a pixel test.

- Keep tests for:
  - nav to all five views;
  - create idea with topic/content/platforms;
  - approve flow;
  - scheduler mode/halt;
  - platform connect/remove; 
  - empty/error states.
- Add or update selectors only for intentional label changes:
  - `New idea` instead of two separate create/preview forms;
  - `Generate drafts` instead of `Preview Drafts (Dry Run)`;
  - dialog titles and confirm text.
- Add an accessibility check:
  - tab order reaches nav → toolbar → table → row detail;
  - focus returns after dialog close;
  - no focus lost during a simulated refresh while a field is focused;
  - `aria-expanded` changes with row detail.
- Add a density check at 1440×900: at least 12 queue rows visible with the status
  strip and page header, and no horizontal scroll.
- Add a mobile check at 390×844: nav tabs reachable, table scrolls inside its
  wrapper, no focus trap.

Commands after implementation (from the repo root):

```bash
just check
uv run python -m pytest -q
uv run python -m pytest tests/e2e/use_cases -q
```

Visual verification is manual plus Playwright screenshots at 1440×900 and
390×844. Do not claim done from a diff alone.

---

## 10. Risks and non-goals

### Risks

1. **Selector churn.** Moving create into a dialog and renaming preview will
   break selectors. Mitigation: decide labels first and update tests in the same
   phase; do not leave dual forms.
2. **WebTUI attribute coupling.** Its CSS expects specific element/attribute
   patterns. Mitigation: curate a small component set, keep app CSS in a later
   layer, and test with the actual static server.
3. **Dense tables on mobile.** 136 rows and 7 columns do not fit 390 px.
   Mitigation: horizontal table scroll inside a wrapper, plus row detail; never
   shrink text below 12 px.
4. **Polling still rebuilds.** A CSS-only redesign leaves the focus bug.
   Mitigation: phase 4 is not optional if the review workflow is to be pleasant.
5. **Feature scope creep.** Publish and compose-check are adjacent but not
   required for the visual redesign. Keep them behind explicit approval; bulk
   approve is included because it replaces an existing blocking workflow.

### Non-goals

- No new backend service, database migration, or auth model.
- No new content-generation behavior.
- No external font, icon package, or CDN.
- No framework or bundler.
- No publishing UI in phase 1–3; the operator-triggered API remains the safety
  boundary until a separate publish-surface spec is approved.

---

## 11. Decisions taken, alternatives left open

Decided:

- WebTUI + Gruvbox Dark Medium, vendored, curated.
- Queue-led Ideas; create in a dialog; remove UUID preview.
- Table + expandable evidence row across list views.
- Runtime status in the rail nav; rail loses per-platform list.
- No framework, no build, no CDN.
- One pattern for dialogs, focus, and status.

Left open intentionally:

- Whether to split `app.js` before or after the visual phases (recommended after).
- Whether to expose `Compose check` in the row detail (recommended phase 3,
  secondary action).
- Whether to expose `Publish` from Contents (recommended separate safety review).

---

## 12. References

- `docs/FRAMEWORK.md` — local-first, browser-first, async-native principles.
- `docs/SPEC.md` — current functional contract.
- `frontend/public/index.html` — current shell and inline CSS.
- `frontend/static/app.js` — current renderers and polling.
- `src/autonomedia/web/routers/` — endpoints used above.
- `tests/e2e/use_cases/` — existing behavior selectors.
- `@webtui/css@0.1.10` (MIT), `@webtui/theme-gruvbox@0.0.3` (MIT).
