# `apis/`

Official-API clients. Each implements the `Client` protocol in `__init__.py`
(`missing`, `verify`, `publish`, `fetch`, `metrics`, `inbox`).

- `mastodon.py`, `bluesky.py`, `threads.py`: their own APIs.
- `buffer.py`: X, LinkedIn and Facebook Pages through Buffer.
- `farcaster.py` (Neynar), `nostr.py` (relays), `lens.py` (GraphQL): API only.
- `github.py`: no platform: the calls that publish an article to the website's
  repository (M43S3), used by `articles/publish.py`.
- `token_store.py`: the private token files Threads and Lens renew into.
- `_http.py`: shared plumbing: bearer headers, `missing_env`, GraphQL
  answers (`graphql_data`), `poll`, bounded concurrent reads
  (`gather_limited`, `READ_CONCURRENCY`; the first error cancels the rest),
  `renewal_lock` (one token renewal at a time), `before_send`, which makes a
  failure before the post request a definite `NotSent` (outcome `failed`)
  instead of `needs_review`, and `after_send`, which makes every failure after
  it unclear (`ApiError` with status `None`, outcome `needs_review`).

`transport(platform)` decides API or browser. Credentials come only from the
environment (`.env`, plus documented names from `~/.env`). Tests may never reach
a real API: `tests/conftest.py` replaces `http_client` and `nostr.open_relay`.
