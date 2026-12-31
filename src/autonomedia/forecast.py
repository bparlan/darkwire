"""The 7-day forecast (plan P5.4): the real selector on a simulated clock.

What would the scheduler post over the next days, if it ran? The forecast
copies the database to a temporary file and, in a separate process pointed at
that copy, steps a simulated clock through ``scheduler.schedule_view`` and
``select_next`` exactly as a tick does, recording each pick as a post in the
copy so caps, gaps, windows, spending and ranking all advance. The live
database is only read (one consistent backup); nothing is published, no event
is written, and the copy is deleted afterwards.

Assumptions, stated in the result: the app runs the whole time (no sleep),
sessions stay as they are now, and no new variant is approved meanwhile.
The scheduler mode and the publishing switch are reported, not applied: the
forecast shows what *would* go out once the scheduler is live.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_DAYS = 7
MAX_DAYS = 14
TICK = timedelta(minutes=15)
EXCERPT = 140


def copy_database(target: Path) -> None:
    """One consistent copy of the live database (SQLite backup API)."""
    from autonomedia.core import database

    with database._db_lock:
        source = database.get_pool()
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()


#: What the selector also reads beside the database: which platforms are
#: connected, and whether a draft's image is there.
BESIDE = ("api_tokens", "media")


@contextmanager
def _beside(folder: Path) -> Iterator[None]:
    """Let the copy see the real access files and images; they are only read.

    The links go before the folder does, so clearing it never follows one.
    """
    from autonomedia.core.config import settings

    links = []
    try:
        for name in BESIDE:
            real = settings.db_path.resolve().parent / name
            if real.is_dir():
                (link := folder / name).symlink_to(real, target_is_directory=True)
                links.append(link)
        yield
    finally:
        for link in links:
            link.unlink()


def _record(conn: sqlite3.Connection, row: dict[str, Any], at: datetime) -> None:
    conn.execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "published_url, last_posted_at) VALUES (?, ?, 'published', ?, ?, ?)",
        (
            row["idea_id"],
            row["platform"],
            row["content_id"],
            "forecast",
            at.isoformat(),
        ),
    )
    conn.commit()


def simulate(start: datetime, days: int) -> list[dict[str, Any]]:
    """Step the real selector; run only against a copy (see ``main``)."""
    from autonomedia import scheduler
    from autonomedia.core.database import get_pool
    from autonomedia.scheduler import pins

    picks: list[dict[str, Any]] = []
    now = start
    end = start + timedelta(days=days)
    while now < end:
        view = scheduler.schedule_view(now, mode="dry")
        window = view["window"]
        # Set times (M40S1) count to the minute and in or out of a window.
        times = [
            at
            for row in view["rows"]
            if row["pin"] == pins.AHEAD and (at := pins.pin_time(row)) is not None
        ]
        waiting = any(row["pin"] == pins.NOW for row in view["rows"])
        if not window["open"] and window["opens_at"] and not waiting:
            # Nothing else is due outside a window: skip to the next opening.
            now = min([datetime.fromisoformat(window["opens_at"]), *times])
            continue
        selected = scheduler.select_next(view)
        if selected is not None:
            _record(get_pool(), selected, now)
            body = selected.get("body") or ""
            picks.append(
                {
                    "at": now.isoformat(),
                    "platform": selected["platform"],
                    "content_id": selected["content_id"],
                    "idea_id": selected["idea_id"],
                    "idea_topic": selected.get("idea_topic"),
                    "spec_id": selected.get("spec_id"),
                    "excerpt": body[:EXCERPT] + ("…" if len(body) > EXCERPT else ""),
                    "rank": selected.get("rank"),
                    "overdue_days": selected.get("overdue_days"),
                    "pinned": selected["pin"] == pins.NOW,
                }
            )
        # The scheduler looks every minute: stop where the next post is due.
        due = [
            datetime.fromisoformat(row["next_due"])
            for row in view["rows"]
            if row["state"] == "waiting" and row["next_due"]
        ]
        due = [at for at in due if at > now]
        now = min([now + TICK, *times, *due])
    return picks


def _switches() -> dict[str, Any]:
    from autonomedia.core.config import registry, settings

    return {
        "scheduler_mode": registry.get("scheduler_mode"),
        "publish_enabled": settings.publish_enabled,
        "windows": settings.posting_windows,
        "timezone": settings.timezone,
    }


#: The child replays at most ``MAX_DAYS`` of ticks; it never needs this long.
FORECAST_TIMEOUT_SECONDS = 120


async def forecast(
    days: int = DEFAULT_DAYS, start: datetime | None = None
) -> dict[str, Any]:
    """Copy the database, run the forecast in a child process, return its picks."""
    days = max(1, min(int(days), MAX_DAYS))
    begin = (start or datetime.now(UTC)).replace(second=0, microsecond=0)
    with tempfile.TemporaryDirectory(prefix="autonomedia-forecast-") as folder:
        copy = Path(folder) / "forecast.db"
        await asyncio.to_thread(copy_database, copy)
        env = {**os.environ, "AUTONOMEDIA_DB_PATH": str(copy)}
        env.pop("AUTONOMEDIA_LOG_FILE", None)
        with _beside(Path(folder)):
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "autonomedia.forecast",
                "--start",
                begin.isoformat(),
                "--days",
                str(days),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out, err = await asyncio.wait_for(
                    process.communicate(), timeout=FORECAST_TIMEOUT_SECONDS
                )
            finally:
                # Cancelled or timed out: never leave the child running over a
                # temp folder that is about to be removed (audit v2.0 B12).
                if process.returncode is None:
                    process.kill()
                    await process.wait()
    if process.returncode != 0:
        raise RuntimeError(f"forecast failed: {err.decode(errors='replace')[-500:]}")
    picks = json.loads(out)
    return {
        "start": begin.isoformat(),
        "days": days,
        "tick_minutes": int(TICK.total_seconds() // 60),
        "assumes": (
            "the app runs throughout, sessions stay as they are now, "
            "and no new variant is approved"
        ),
        **_switches(),
        "picks": picks,
    }


def main(argv: list[str] | None = None) -> None:
    """Child process: forecast against the copy in AUTONOMEDIA_DB_PATH."""
    parser = argparse.ArgumentParser(prog="autonomedia.forecast")
    parser.add_argument("--start", required=True)
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    args = parser.parse_args(argv)
    if "forecast" not in Path(os.environ.get("AUTONOMEDIA_DB_PATH", "")).name:
        sys.exit("refusing to forecast against anything but a forecast copy")
    from autonomedia.core.database import init_db

    init_db()
    start = datetime.fromisoformat(args.start)
    json.dump(simulate(start, args.days), sys.stdout)


if __name__ == "__main__":
    main()


__all__ = ["DEFAULT_DAYS", "MAX_DAYS", "copy_database", "forecast", "simulate"]
