# `research/`

Hot topics, run only when the operator asks (CLI `research run` or the Topics
page). Nothing here posts.

`sources.py` (public feeds) → `fetch.py` (concurrent, cached) → `cluster.py`
(topics by the model when it is on, plain code otherwise) → `store.py`
(runs, items, topics). `pipeline.py` runs it as a job.
