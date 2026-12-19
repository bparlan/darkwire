"""Hot-topic research commands."""

import argparse
import asyncio
import json
import sys
from typing import Any

from autonomedia.cli.commands.parsing import Subparsers
from autonomedia.core.database import (
    init_db,
)


def _print_run(run: dict[str, Any]) -> None:
    stats = run.get("source_stats") or {}
    print(
        f"run {run['id']}  {run['status']}  {run.get('created_at', '')[:16]}  "
        f"method={run.get('method') or '-'}  topics={len(run.get('topics', []))}  "
        f"items={run.get('item_count', 0)}"
    )
    for key, stat in (stats.get("sources") or {}).items():
        state = f"{stat['items']} items" if stat["ok"] else f"FAILED {stat['error']}"
        print(f"  {key:<15}{state}")
    for topic in run.get("topics", []):
        brands = f"  [{', '.join(topic['brand_keys'])}]" if topic["brand_keys"] else ""
        print(f"  #{topic['id']} {topic['title']}{brands}")
        if topic["context"]:
            print(f"      {topic['context']}")
        for item in topic["items"][:3]:
            print(f"      - ({item['source']}) {item['title']}")


def cmd_research(args: argparse.Namespace) -> None:
    """Run hot-topic research now, or list and show archived runs."""
    from autonomedia.core import jobs
    from autonomedia.research import pipeline, store

    init_db()
    if args.action == "list":
        runs = store.list_runs(args.limit)
        if args.json:
            print(json.dumps(runs, indent=2))
            return
        for run in runs:
            print(
                f"  {run['id']:>4}  {run['created_at'][:16]}  {run['status']:<8}"
                f"{run['topic_count']:>3} topics {run['item_count']:>4} items"
            )
        if not runs:
            print("no research runs yet")
        return
    if args.action == "show":
        if args.run_id is None:
            raise SystemExit("research show needs a run id")
        detail = store.run_detail(args.run_id)
        if detail is None:
            raise SystemExit(f"no research run {args.run_id}")
        print(json.dumps(detail, indent=2) if args.json else "", end="")
        if not args.json:
            _print_run(detail)
        return
    run, _created = pipeline.queue_run()
    # Claim the run's job as the worker would, so the app never runs it twice.
    while (job := jobs.claim_next(pipeline.JOB_KIND)) is not None:
        if int(job["payload"]["run_id"]) == run["id"]:
            break
        asyncio.run(pipeline.handle(job))  # an older leftover; finished ones skip
        jobs.finish(job["id"])
    if job is None:
        print(f"run {run['id']} is already running in the app; see Topics")
        return
    print(f"research run {run['id']}: reading sources…")
    asyncio.run(pipeline.run(run["id"]))
    jobs.finish(job["id"])
    detail = store.run_detail(run["id"])
    assert detail is not None
    _print_run(detail)
    if detail["status"] == store.FAILED:
        sys.exit(1)


def add_research(subparsers: Subparsers) -> None:
    """Register ``research``."""
    research_parser = subparsers.add_parser(
        "research",
        help="Hot topics: run research now (reads public feeds), list or show runs",
    )
    research_parser.add_argument(
        "action", nargs="?", default="list", choices=("run", "list", "show")
    )
    research_parser.add_argument("run_id", nargs="?", type=int)
    research_parser.add_argument("--limit", type=int, default=20)
    research_parser.add_argument("--json", action="store_true", help="Print JSON")
    research_parser.set_defaults(func=cmd_research)
