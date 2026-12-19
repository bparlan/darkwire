# `web/`

- `app.py`: the FastAPI app. Its lifespan migrates the database and, only when
  started by `autonomedia`, runs the scheduler, backups and the job worker.
- `main.py`: `autonomedia` entry point; binds `127.0.0.1:8000` by default.
- `guard.py`: refuses foreign `Host` headers and cross-site requests.
- `validation.py`: `require_platform`, shared by the routers.
- `routers/`: one router per page or resource under `/api/...`.

Async route handlers must not call blocking helpers
(`tests/unit/test_async_routes.py` enforces it).
