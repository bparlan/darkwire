# src/autonomedia/web/app.py

"""The FastAPI app: every router under ``/api``, the rail's static files and ``/``.

The scheduler, worker and maintenance loops run only when
``autonomedia.web.main`` sets ``app.state.run_scheduler``; see ``lifespan``.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from autonomedia import __version__
from autonomedia.core import backup, events
from autonomedia.core.config import PROJECT_ROOT
from autonomedia.core.config import settings as runtime_settings
from autonomedia.core.database import init_db
from autonomedia.telegram.bot import run_bot
from autonomedia.worker import run_worker

from .guard import RequestGuard
from .routers import (
    alerts,
    articles,
    audiences,
    brands,
    campaigns,
    categories,
    chat,
    compose,
    connect,
    connections,
    contents,
    engagement,
    first_post,
    health,
    ideas,
    media,
    notes,
    preview,
    publish,
    questions,
    rail,
    research,
    reserve,
    review,
    schedule,
    settings,
    site,
    stats,
    suggestions,
    telegram,
    texts,
    timeline,
    today,
)

logger = logging.getLogger("autonomedia.web")

FRONTEND_DIR = PROJECT_ROOT / "frontend"
# How long shutdown waits for a tick in progress (a publish mid-click) before
# cancelling it. The login agent's ExitTimeOut is longer than this.
SHUTDOWN_GRACE_SECONDS = 60.0


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Migrate on boot; run the scheduler loop when ``autonomedia`` asked for it.

    A plain ``uvicorn autonomedia.web.app:app`` (tests, E2E) never schedules:
    only ``autonomedia.web.main`` sets ``app.state.run_scheduler`` after it
    holds the instance lock.
    """
    from autonomedia import scheduler  # local: tests patch run_scheduler
    from autonomedia.publish import run_publish  # the app wires publish in

    await asyncio.to_thread(init_db)
    if not getattr(app.state, "run_scheduler", False):
        yield
        return
    await asyncio.to_thread(
        events.record,
        "app.started",
        role="app",
        version=__version__,
        launched_by=runtime_settings.launched_by,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(
        scheduler.run_scheduler(stop=stop, publisher=run_publish), name="scheduler"
    )
    maintenance = asyncio.create_task(backup.run_maintenance(stop), name="maintenance")
    worker = asyncio.create_task(run_worker(stop), name="worker")
    inbox = asyncio.create_task(run_bot(stop), name="telegram")
    logger.info("scheduler loop started")
    try:
        yield
    finally:
        stop.set()
        with suppress(Exception):
            await asyncio.wait_for(maintenance, 10)
        # A rewrite in flight is cut off; its job is queued again next start.
        # A message not kept yet stays at Telegram until it is asked for again.
        for side_task in (worker, inbox):
            side_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await side_task
        try:
            await asyncio.wait_for(asyncio.shield(task), SHUTDOWN_GRACE_SECONDS)
        except TimeoutError:
            logger.warning("scheduler tick outlived the shutdown grace; cancelling")
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        logger.info("scheduler loop stopped")
        await asyncio.to_thread(events.record, "app.stopped", role="app", clean=True)


app = FastAPI(
    title="Autonomedia API",
    description="Main API for Autonomedia services",
    version=__version__,
    lifespan=lifespan,
)
app.state.run_scheduler = False

# FastAPI's schema and docs pages. Served only with ``AUTONOMEDIA_API_DOCS=1``
# (the API has no login, audit A15); read per request, because ``.env`` is
# loaded after this module is imported.
API_DOC_PATHS = frozenset(
    {app.docs_url, app.redoc_url, app.openapi_url, app.swagger_ui_oauth2_redirect_url}
    - {None}
)


@app.middleware("http")
async def api_docs_opt_in(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Answer 404 for the docs and schema unless the operator turned them on."""
    if request.url.path in API_DOC_PATHS and not runtime_settings.api_docs:
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return await call_next(request)


# The dashboard may never be framed (clickjacking, audit v2.0 C1): a framed
# page's own requests are same-origin, so lured clicks could publish or halt.
DASHBOARD_FRAME_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
}


@app.middleware("http")
async def no_cache_dashboard(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Keep the local rail's HTML and JS fresh after each edit, and unframeable."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers.update(DASHBOARD_FRAME_HEADERS)
    return response


# Added last, so it runs first: refuse foreign hosts and cross-site writes
# before any other middleware or route sees the request.
app.add_middleware(RequestGuard)

app.include_router(health.router, prefix="/api")
app.include_router(ideas.router, prefix="/api")
app.include_router(media.router, prefix="/api")
app.include_router(notes.router, prefix="/api")
app.include_router(telegram.router, prefix="/api")
app.include_router(site.router, prefix="/api")
app.include_router(articles.router, prefix="/api")
app.include_router(questions.router, prefix="/api")
app.include_router(audiences.router, prefix="/api")
app.include_router(categories.router, prefix="/api")
app.include_router(campaigns.router, prefix="/api")
app.include_router(preview.router, prefix="/api")
app.include_router(connections.router, prefix="/api")
app.include_router(connect.router, prefix="/api")
app.include_router(connect.callback_router)
app.include_router(contents.router, prefix="/api")
app.include_router(brands.router, prefix="/api")
app.include_router(compose.router, prefix="/api")
app.include_router(publish.router, prefix="/api")
app.include_router(schedule.router, prefix="/api")
app.include_router(rail.router, prefix="/api")
app.include_router(first_post.router, prefix="/api")
app.include_router(stats.router, prefix="/api")
app.include_router(settings.router, prefix="/api")
app.include_router(reserve.router, prefix="/api")
app.include_router(review.router, prefix="/api")
app.include_router(texts.router, prefix="/api")
app.include_router(timeline.router, prefix="/api")
app.include_router(today.router, prefix="/api")
app.include_router(suggestions.router, prefix="/api")
app.include_router(suggestions.progress_router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(alerts.router, prefix="/api")
app.include_router(research.router, prefix="/api")
app.include_router(engagement.router, prefix="/api")
app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")


@app.get("/", response_class=HTMLResponse)
def read_root() -> HTMLResponse:
    """Serve the rail's ``index.html``."""
    index = FRONTEND_DIR / "public" / "index.html"
    return HTMLResponse(index.read_text(encoding="utf-8"))
