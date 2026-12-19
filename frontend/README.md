# `frontend/`

The dashboard: `public/index.html` plus ES modules in `static/` (no bundler).

- `static/app.js`: entry; wires buttons and dialogs, then starts polling.
- Section modules: `ideas.js`, `contents.js`, `scheduler.js`, `platforms.js`,
  `brands.js`, `composer_check.js`, `views.js` (section switching), `status.js`
  (header indicators), `shared.js` (formatting and labels).
- Page modules: `rail.js`, `review.js`, `inbox.js`, `topics.js`, `timeline.js`,
  `stats.js`, `settings.js`, `first_post.js`, `brand_usage.js`, `idea_edit.js`,
  `activity.js`, `ui.js`, `icons.js`.
- `static/vendor/webtui/`: vendored CSS (see its `PROVENANCE.md`).

Render with `createElement` and `textContent`; do not use `innerHTML` with data.
A `let` exported by one module is reassigned only inside that module.
