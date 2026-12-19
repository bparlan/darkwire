"""One research run, start to finish, and the ``research`` job that runs it.

1. Fetch the enabled sources (``fetch``); a failing source is recorded and the
   run ends ``partial``.
2. Normalize and drop duplicates in code: the same canonical URL, then a title
   at least ``TITLE_SIMILARITY`` alike. A duplicate is kept, pointing at the
   item it repeats, so a topic shows every source that carried the story.
3. Store the items, then group the kept ones into topics (``cluster``).
4. Match ledger brands and ideas to each topic in code.
5. Store the topics and close the run, with one ``research.finished`` event.

Runs start only from a click (``POST /api/research/runs`` or the CLI); the
job never plans work by itself.
"""

from __future__ import annotations

import asyncio
import logging
import re
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from autonomedia.core import events, jobs
from autonomedia.core.config import settings
from autonomedia.core.database import _db_lock, get_pool, list_brands
from autonomedia.research import store
from autonomedia.research.cluster import cluster
from autonomedia.research.fetch import fetch_all, prune_cache
from autonomedia.research.sources import Item, Params

logger = logging.getLogger("autonomedia.research")

JOB_KIND = "research"
TITLE_SIMILARITY = 0.85
MIN_BRAND_CHARS = 3
RELATED_IDEAS = 5

_TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|ref$|ref_src$|mc_)", re.I)


# --- normalize and dedupe -----------------------------------------------------
def canonical_url(url: str) -> str:
    """Lower-case host without ``www.``, no fragment, no tracking parameters."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    query = urlencode(
        [(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.match(k)]
    )
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, query, ""))


def _title_key(title: str) -> str:
    # Google News appends " - Publisher"; compare the headline only.
    head = re.sub(r"\s+[-–|]\s+[^-–|]{2,60}$", "", title)
    return " ".join(re.findall(r"\w+", head.casefold()))


def dedupe(items: list[Item]) -> list[dict[str, Any]]:
    """Items as dicts in best-first order; ``dup_of`` is the index repeated.

    Best first: the higher signal, then the higher rank, wins the original.
    """
    ordered = sorted(items, key=lambda item: (-(item.signal or 0), item.rank))
    rows: list[dict[str, Any]] = []
    by_url: dict[str, int] = {}
    titles: list[tuple[int, str]] = []
    for item in ordered:
        row = item.as_dict()
        row["dup_of"] = None
        url = canonical_url(item.url)
        key = _title_key(item.title)
        original = by_url.get(url)
        if original is None and len(key) >= 12:
            for index, other in titles:
                if SequenceMatcher(None, key, other).ratio() >= TITLE_SIMILARITY:
                    original = index
                    break
        if original is not None:
            row["dup_of"] = original
        else:
            by_url[url] = len(rows)
            titles.append((len(rows), key))
        rows.append(row)
    return rows


# --- brands and ideas, matched in code ----------------------------------------
def brand_patterns(brands: list[dict[str, Any]]) -> dict[str, re.Pattern[str]]:
    """A whole-word, case-blind pattern per brand: its key and display name."""
    patterns: dict[str, re.Pattern[str]] = {}
    for brand in brands:
        names = {
            name.strip()
            for name in (brand["key"], str(brand.get("display_name") or ""))
            if len(name.strip()) >= MIN_BRAND_CHARS
        }
        if names:
            alternation = "|".join(
                re.escape(name) for name in sorted(names, key=len, reverse=True)
            )
            patterns[brand["key"]] = re.compile(
                rf"(?<![\w@#])(?:{alternation})(?!\w)", re.I
            )
    return patterns


def match_brands(text: str, patterns: dict[str, re.Pattern[str]]) -> list[str]:
    """Return the keys of the brands whose pattern occurs in ``text``."""
    return [key for key, pattern in patterns.items() if pattern.search(text)]


def related_ideas(brand_keys: list[str]) -> list[str]:
    """Live ideas that name one of these brands, by token or imported mention."""
    if not brand_keys:
        return []
    from autonomedia.content.brand_usage import usage

    wanted = {key.casefold() for key in brand_keys}
    ideas: list[str] = []
    for row in usage()["brands"]:
        if row["key"].casefold() in wanted:
            ideas.extend(i for i in row["ideas"] if i not in ideas)
    return ideas[:RELATED_IDEAS]


def watch_terms() -> tuple[str, ...]:
    """The watch-term setting plus each ledger brand's display name."""
    terms = list(settings.research_terms)
    for brand in list_brands():
        name = str(brand.get("display_name") or brand["key"]).strip()
        if name and name.casefold() not in {t.casefold() for t in terms}:
            terms.append(name)
    return tuple(terms)


def params() -> Params:
    """Build source parameters from the Research settings and the watch terms."""
    return Params(
        terms=watch_terms(),
        subreddits=settings.research_subreddits,
        region=settings.research_region,
        language=settings.research_language,
        mastodon_instance=settings.research_mastodon_instance,
    )


# --- the run ------------------------------------------------------------------
async def run(run_id: int, *, get: Any = None, ask: Any = None) -> dict[str, Any]:
    """Execute one queued run; never raises (a crash ends the run ``failed``)."""
    await asyncio.to_thread(store.start_run, run_id)
    try:
        return await _run(run_id, get=get, ask=ask)
    except Exception as exc:  # noqa: BLE001 - recorded on the run and as an event
        logger.exception("research run failed", extra={"run_id": run_id})
        error = f"{type(exc).__name__}: {exc}"[:500]
        await asyncio.to_thread(_record_failed_run, run_id, error)
        return {"run_id": run_id, "status": store.FAILED}


def _record_failed_run(run_id: int, error: str) -> None:
    store.finish_run(
        run_id,
        status=store.FAILED,
        method=None,
        source_stats={},
        topics=[],
        error=error,
    )
    events.record("research.failed", run_id=run_id, error=error)


async def _run(run_id: int, *, get: Any, ask: Any) -> dict[str, Any]:
    # Only the fetch and the model call are async; settings, SQLite and the
    # deduplication run in worker threads (audit v2.0 E1).
    keys, run_params, limit = await asyncio.to_thread(_inputs)
    fetched, stats = await fetch_all(keys, run_params, get=get, limit=limit)
    rows, ids, kept = await asyncio.to_thread(_store_items, run_id, fetched, stats)
    result = await cluster(kept, ask=ask)
    return await asyncio.to_thread(_finish, run_id, rows, ids, kept, result, stats)


def _inputs() -> tuple[list[str], Params, int]:
    return (
        sorted(settings.research_sources),
        params(),
        settings.research_items_per_source,
    )


def _store_items(
    run_id: int, fetched: list[Any], stats: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[int], list[dict[str, Any]]]:
    for key, stat in stats.items():
        if not stat["ok"]:
            events.record(
                "research.source_failed", run_id=run_id, source=key, error=stat["error"]
            )
    rows = dedupe(fetched)
    ids = store.save_items(run_id, rows)
    kept = [
        {**row, "id": ids[index]}
        for index, row in enumerate(rows)
        if row["dup_of"] is None
    ]
    return rows, ids, kept


def _finish(
    run_id: int,
    rows: list[dict[str, Any]],
    ids: list[int],
    kept: list[dict[str, Any]],
    result: Any,
    stats: dict[str, Any],
) -> dict[str, Any]:
    patterns = brand_patterns(list_brands())
    by_id = {row["id"]: row for row in kept}
    duplicates: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        if row["dup_of"] is not None:
            duplicates.setdefault(ids[row["dup_of"]], []).append(row)
    topics = []
    for topic in result.topics:
        cited = [by_id[i] for i in topic["item_ids"]]
        for item_id in topic["item_ids"]:
            cited.extend(duplicates.get(item_id, []))
        text = " ".join(
            [topic["title"], topic["context"]]
            + [f"{row['title']} {row['snippet']}" for row in cited]
        )
        brand_keys = match_brands(text, patterns)
        topics.append(
            {
                **topic,
                "brand_keys": brand_keys,
                "idea_ids": related_ideas(brand_keys),
            }
        )

    failed = [key for key, stat in stats.items() if not stat["ok"]]
    status = store.PARTIAL if failed else store.DONE
    if failed and len(failed) == len(stats):
        status = store.FAILED
    summary = {
        "sources": stats,
        "items": len(rows),
        "duplicates": len(rows) - len(kept),
        "dropped_topics": result.dropped,
        "note": result.note,
    }
    store.finish_run(
        run_id,
        status=status,
        method=result.method,
        source_stats=summary,
        topics=topics,
        error="every source failed" if status == store.FAILED else None,
    )
    prune_cache()
    events.record(
        "research.failed" if status == store.FAILED else "research.finished",
        run_id=run_id,
        status=status,
        topics=len(topics),
        items=len(rows),
        method=result.method,
        failed_sources=failed,
    )
    return {"run_id": run_id, "status": status, "topics": len(topics)}


# --- the job ------------------------------------------------------------------
def queue_run() -> tuple[dict[str, Any], bool]:
    """Create a run and its job; ``(run, False)`` when one is already active."""
    research_run, created = store.create_run()
    if created:
        jobs.enqueue(JOB_KIND, str(research_run["id"]), {"run_id": research_run["id"]})
    return research_run, created


def plan() -> dict[str, Any]:
    """Research is click-only: the worker never plans a run by itself."""
    return {"queued": 0}


def ready() -> bool:
    """Tell the worker research jobs may run now; there is no precondition."""
    return True


async def handle(job: dict[str, Any]) -> dict[str, Any]:
    """Run the research run a worker job names, unless it already finished.

    Args:
        job: The queued job; ``job["payload"]["run_id"]`` names the run.

    Returns:
        ``{"run_id", "skipped": True}`` when the run is missing or finished,
        else the result of ``run``.
    """
    run_id = int(job["payload"]["run_id"])
    current = await asyncio.to_thread(store.get_run, run_id)
    if current is None or current["status"] in store.FINISHED:
        return {"run_id": run_id, "skipped": True}
    return await run(run_id)


def recover_interrupted() -> int:
    """A run left ``running`` by a crash goes back to ``queued``; its job resumes."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE research_runs SET status = ? WHERE status = ?",
            (store.QUEUED, store.RUNNING),
        )
        conn.commit()
        return int(cursor.rowcount)


__all__ = [
    "JOB_KIND",
    "brand_patterns",
    "canonical_url",
    "dedupe",
    "handle",
    "match_brands",
    "params",
    "plan",
    "queue_run",
    "ready",
    "related_ideas",
    "run",
    "watch_terms",
]
