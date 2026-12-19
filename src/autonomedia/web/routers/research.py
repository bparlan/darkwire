"""Hot topics (plan Phase 7): start a research run, browse the archive.

``POST /api/research/runs`` only queues a run and wakes the worker; the
fetching and clustering happen in the ``research`` job, never on a request.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Response

from autonomedia import worker
from autonomedia.core.config import registry, settings
from autonomedia.core.database import init_db
from autonomedia.research import pipeline, store
from autonomedia.research.sources import SOURCES

router = APIRouter(prefix="/research")


@router.get("/sources")
def get_sources() -> dict[str, Any]:
    """The source registry with what the Research settings switch on."""
    init_db()
    enabled = settings.research_sources
    params = pipeline.params()
    return {
        "sources": [
            {
                "key": source.key,
                "label": source.label,
                "signal": source.signal,
                "enabled": source.key in enabled,
                "feeds": len(source.urls(params)),
            }
            for source in SOURCES.values()
        ],
        "terms": list(params.terms),
        "subreddits": list(params.subreddits),
        "region": params.region,
        "worker": worker.running(),
    }


@router.post("/runs", status_code=202)
async def start_run(response: Response) -> dict[str, Any]:
    """Queue one run; while one is active, return that one (``200``)."""
    if not registry.get("research_sources"):
        raise HTTPException(422, "No research source is switched on in Settings.")
    run, created = await asyncio.to_thread(pipeline.queue_run)
    worker.wake()
    if not created:
        response.status_code = 200
    return {"run": run, "created": created, "worker": worker.running()}


@router.get("/runs")
def get_runs(limit: int = 30) -> dict[str, Any]:
    """List research runs newest first, with topic and item counts (1-200)."""
    init_db()
    return {"runs": store.list_runs(max(1, min(limit, 200)))}


@router.get("/runs/{run_id}")
def get_run(run_id: int) -> dict[str, Any]:
    """Return one research run with its topics, each carrying its cited items.

    Raises:
        HTTPException: 404 when no run has this id.
    """
    init_db()
    run = store.run_detail(run_id)
    if run is None:
        raise HTTPException(404, f"No research run {run_id}.")
    return run
