# `site/`

The operator's website as the Library shows it (M42S1; `docs/specs/M42S1.md`).

| Module | Holds |
|---|---|
| `feed.py` | pure: the site's address, and `/blog.json` parsed into posts or refused |
| `text.py` | pure: a post's Markdown as passages and questions; no quotes, lists or code |
| `share.py` | what *Share* offers, and one to three ideas from a post (M42S2) |
| `job.py` | reads the list (on request, and once a day as the worker job `site`), and what the page shows |

- Storage: `core/database/site_posts.py`. Fetching: `research/fetch.py`, without its cache.
- Everything read is data: links off the site's host are dropped, texts are shown as text.
- A list that cannot be right is refused as a whole and changes nothing.
