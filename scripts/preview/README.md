# scripts/preview/

`just preview`: the real Darkwire with sample data and a pretend world.

| File | Holds |
|---|---|
| `__main__.py` | which data: go on, `fresh`, or a copy of a backup |
| `fence.py` | the lock: no network, no other program, none of the shell's settings |
| `world.py` | pretend Mastodon, Bluesky, Threads, Buffer, Farcaster, website and GitHub |
| `chat.py` | pretend Telegram, both sides |
| `sample.py` | the made-up content |
| `serve.py`, `pretend.html` | puts the world around Darkwire; the page that shows it |

A new service in Darkwire gets a pretend one here. Until then its calls are answered with 404, and anything
that goes around `apis.http_client` runs into the fence. Tests: `tests/unit/test_preview.py`,
`tests/e2e/use_cases/test_preview.py`.
