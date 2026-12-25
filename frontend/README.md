# `frontend/`

The dashboard: `public/index.html` plus ES modules in `static/` (no bundler).

- `static/app.js`: entry; wires buttons and dialogs, then starts polling.
- `static/api.js`: every request to `/api` goes through it. `getJSON` and
  `sendJSON` throw an `ApiError` with the server's `detail` (else
  `HTTP <status>`); `request` returns the raw response. `onRequest` lets a
  module watch requests (the activity bar uses it; nothing patches
  `window.fetch`).
- Section modules: `ideas.js` (the Library list: one row per campaign,
  filters, ticked rows), `library_rows.js` (what a row says),
  `campaign_page.js` (a campaign's page), `bulk.js` (change several ideas),
  `calendar.js` (the week, moving posts), `forecast.js` (next posts), `campaigns.js` (join and leave),
  `idea_form.js` (new-idea dialog, platform picker), `quick_box.js` (its quick
  box: what was read from the text), `writing.js` (drafts being written),
  `idea_detail.js` (one idea on its page: text, controls, draft cards), `idea_actions.js`
  (what an idea's buttons do), `ideas_state.js` (state they share and the
  refresh they call), `contents.js`, `scheduler.js`, `platforms.js`,
  `connect_dialog.js` (connect a platform without pasting a key, M28),
  `brands.js`, `composer_check.js`, `views.js` (section switching),
  `command_box.js` (the `Cmd K` field), `commands.js` (what it finds and runs),
  `chat.js` (the chat drawer), `status.js`
  (header indicators), `shared.js` (formatting and labels).
- Page modules: `rail.js`, `review.js`, `inbox.js`, `notes.js`, `questions.js`, `articles.js`, `markdown.js` (its preview, no HTML), `site_posts.js`, `share_dialog.js`, `topics.js`, `history.js`,
  `results.js`, `stats_details.js` (its Details),
  `platform_settings.js` (a platform's own settings on its card), `settings.js`, `first_post.js`, `brand_usage.js`, `idea_edit.js`,
  `activity.js`, `ui.js`, `icons.js`.
- `static/vendor/webtui/`: vendored CSS (see its `PROVENANCE.md`).

Render with `createElement` and `textContent`; do not use `innerHTML` with data.
A `let` exported by one module is reassigned only inside that module.
