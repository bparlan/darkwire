"""Time the read paths the dashboard polls, on a synthetic database.

Seeds a throwaway SQLite file (never the operator's) with a year of plausible
personal-tool volume, then times each hot path a few times and prints the
median. ``--profile NAME`` prints the top cumulative calls for one path.

Usage::

    uv run python scripts/checks/bench_hot_paths.py
    uv run python scripts/checks/bench_hot_paths.py --profile rail
"""

from __future__ import annotations

import argparse
import cProfile
import json
import os
import pstats
import random
import statistics
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

IDEAS = 300
PLATFORMS = ("mastodon", "bluesky", "threads", "x", "linkedin")
PUBLISHES = 3000
EVENTS = 40000
REPEATS = 5


def _isolate(tmp: Path) -> None:
    """Point every path and switch at the temp dir before importing the app."""
    os.environ.update(
        AUTONOMEDIA_DB_PATH=str(tmp / "bench.db"),
        BROWSER_DATA_DIR=str(tmp / "profiles"),
        AUTONOMEDIA_HOME_ENV=str(tmp / "no-home.env"),
        AUTONOMEDIA_LOG_FILE="off",
        AUTONOMEDIA_LLM="off",
        POSTING_WINDOWS="any",
        PUBLISH_PLATFORMS=",".join(PLATFORMS),
    )


def _seed(now: datetime) -> None:
    from autonomedia.core.database import (
        approve_content,
        get_pool,
        init_db,
        save_content,
        store_idea,
    )

    rng = random.Random(7)
    init_db()
    contents: list[tuple[str, str, str]] = []
    for n in range(IDEAS):
        platforms = rng.sample(PLATFORMS, k=3)
        kind = "recurring" if n % 3 == 0 else "one_shot"
        idea = store_idea(f"Topic {n}", f"Body {n}.", platforms, kind=kind)
        for platform in platforms:
            row = save_content(idea, platform, f"Draft {n} for {platform}.")
            if rng.random() < 0.7:
                approve_content(row["id"])
            contents.append((idea, platform, row["id"]))
    conn = get_pool()
    for _ in range(PUBLISHES):
        idea, platform, content_id = rng.choice(contents)
        at = now - timedelta(days=rng.uniform(0, 365))
        conn.execute(
            "INSERT INTO post_history (idea_id, platform, status, content_id, "
            "last_posted_at, published_url) VALUES (?, ?, 'published', ?, ?, ?)",
            (idea, platform, content_id, at.isoformat(), f"https://e.x/{_}"),
        )
    # A year of events: mostly scheduler decisions and checks; about two
    # publish events (claim + outcome) per published post.
    kinds = ["scheduler.decision", "publish.claimed", "publish.published"]
    weights = [0.85, 0.075, 0.075]
    step = timedelta(days=365) / EVENTS
    conn.executemany(
        "INSERT INTO events (ts, kind, level, platform, data) VALUES (?, ?, ?, ?, ?)",
        [
            (
                (now - step * (EVENTS - i)).isoformat(),
                rng.choices(kinds, weights)[0],
                "info",
                rng.choice(PLATFORMS),
                json.dumps({"n": i}),
            )
            for i in range(EVENTS)
        ],
    )
    conn.commit()


def _paths(now: datetime) -> dict[str, Callable[[], Any]]:
    from autonomedia import rail, review, scheduler, stats
    from autonomedia.core import events
    from autonomedia.core.database import list_contents

    return {
        "rail": lambda: rail.rail_payload(now),
        "schedule_view": lambda: scheduler.schedule_view(now),
        "stats_30d": lambda: stats.collect(days=30, now=now),
        "review_queue": review.queue,
        "list_contents": lambda: list_contents(latest_only=True, limit=None),
        "events_latest": lambda: events.latest("scheduler.decision"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", help="profile one path by name")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        _isolate(Path(tmp))
        now = datetime.now(UTC)
        _seed(now)
        paths = _paths(now)
        if args.profile:
            profiler = cProfile.Profile()
            profiler.runcall(paths[args.profile])
            pstats.Stats(profiler).sort_stats("cumulative").print_stats(25)
            return
        for name, call in paths.items():
            times = []
            for _ in range(REPEATS):
                started = time.perf_counter()
                call()
                times.append((time.perf_counter() - started) * 1000)
            print(f"{name:16} median {statistics.median(times):8.1f} ms")


if __name__ == "__main__":
    main()
