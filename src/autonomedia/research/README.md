# `research/`

Hot topics, run only when the operator asks (CLI `research run` or the Topics
page). Nothing here posts.

`sources.py` (public feeds) → `fetch.py` (concurrent, cached) → `cluster.py`
(topics by the model when it is on, plain code otherwise) → `store.py`
(runs, items, topics). `pipeline.py` runs it as a job.

Only public http(s) URLs are read: the Mastodon instance must be a bare public
host name, every URL and redirect target must resolve to public addresses
(`core/netutil.py`), bodies are capped while streaming, and feed links that
are not http(s) are dropped.
