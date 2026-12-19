# `apis/`

Official-API clients. Each implements the `Client` protocol in `__init__.py`
(`missing`, `verify`, `publish`, `fetch`, `metrics`, `inbox`).

- `mastodon.py`, `bluesky.py`, `threads.py`: their own APIs.
- `buffer.py`: X, LinkedIn and Facebook Pages through Buffer.
- `farcaster.py` (Neynar), `nostr.py` (relays), `lens.py` (GraphQL): API only.
- `token_store.py`: the private token files Threads and Lens renew into.

`transport(platform)` decides API or browser. Credentials come only from the
environment (`.env`, plus documented names from `~/.env`). Tests may never reach
a real API: `tests/conftest.py` replaces `http_client` and `nostr.open_relay`.
