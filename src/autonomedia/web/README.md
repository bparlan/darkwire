# `web/`

- `app.py`: the FastAPI app. Its lifespan migrates the database and, only when
  started by `autonomedia`, runs the scheduler, backups and the job worker.
  `/docs` and `/openapi.json` answer 404 unless `AUTONOMEDIA_API_DOCS=1`.
- `main.py`: `autonomedia` entry point; binds `127.0.0.1:8000` by default and
  refuses a non-loopback host unless `AUTONOMEDIA_ALLOW_REMOTE_BIND=1`.
- `guard.py`: refuses foreign `Host` headers and cross-site requests.
- `validation.py`: `require_platform`, shared by the routers.
- `routers/`: one router per page or resource under `/api/...`.

Async route handlers must not call blocking helpers
(`tests/unit/test_async_routes.py` enforces it). Routers do not call
`init_db`: the lifespan migrates, and the first query on a fresh connection
does too (`core/database/connection.get_pool`). Routes that launch a browser
are POSTs.
