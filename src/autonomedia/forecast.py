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
After the operator moved a post (``hold``), the others keep the day and window
they had: :func:`settle` gives those that would shift without need their old time.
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
from collections.abc import Iterable, Iterator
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


def _leave_out_idle_platforms() -> None:
    """Take texts for platforms that are off out of the copy: they never post.

    They ask for no room and hold nobody back, so the picks stay the same; a
    text less is judged at every step. The idea that posted first stays: when
    the rhythm has settled is counted from it.
    """
    from autonomedia.core.config import settings
    from autonomedia.core.database import get_pool

    on = sorted(settings.publishable_platforms)
    marks = ", ".join("?" for _ in on)
    conn = get_pool()
    conn.execute(
        f"UPDATE contents SET approved_at = NULL WHERE platform NOT IN ({marks}) "
        "AND idea_id IS NOT (SELECT p.idea_id FROM post_history p "
        "JOIN contents c ON c.idea_id = p.idea_id AND c.approved_at IS NOT NULL "
        "WHERE p.status = 'published' ORDER BY p.last_posted_at LIMIT 1)",
        on,
    )
    conn.commit()


def slot(at: str) -> tuple[str, str]:
    """The day and posting window of a time: what a post keeps when others move."""
    from autonomedia.core import windows
    from autonomedia.core.config import settings
    from autonomedia.core.timeutil import local_zone

    when = datetime.fromisoformat(at)
    window = windows.state(when, settings.posting_windows, settings.timezone)
    closes = window["closes_at"] if window["open"] else None
    day = when.astimezone(local_zone()).date().isoformat()
    return day, closes.isoformat() if closes else ""


#: Rounds of giving posts their old time back before the plan is taken as it is.
SETTLE_ROUNDS = 3


def settle(start: datetime, days: int, hold: dict[str, Any]) -> dict[str, Any]:
    """The days after a move, with every other post where it was if it can be.

    ``hold`` has the ``moved`` post's id and ``shown``: the time each planned post
    had before; ``soft`` are posts an earlier move kept in place, which are free
    again. A post that would change its day or window gets its old time as a set
    one (``kept``); one that cannot go out there is left to the scheduler.
    """
    from autonomedia.core.config import settings
    from autonomedia.core.database import get_pool

    conn = get_pool()

    def run() -> tuple[list[dict[str, Any]], dict[str, str]]:
        conn.execute("DELETE FROM post_history WHERE published_url = 'forecast'")
        conn.commit()
        found = simulate(start, days)
        return found, {pick["content_id"]: pick["at"] for pick in found}

    def pin(ids: Iterable[str], at: bool) -> None:
        conn.executemany(
            "UPDATE contents SET pinned_at = ? WHERE id = ? AND approved_at NOT NULL",
            [(shown[key] if at else None, key) for key in ids],
        )
        conn.commit()

    moved = hold["moved"]
    conn.executemany(
        "UPDATE contents SET pinned_at = NULL WHERE id = ?",
        [(key,) for key in hold.get("soft", ())],
    )
    #: The times the operator set: they come before any post that only stays.
    chosen = {
        row["id"]: str(row["pinned_at"])
        for row in conn.execute(
            "SELECT id, pinned_at FROM contents WHERE pinned_at NOT NULL"
        )
    }
    platform_of = {
        found["id"]: found["platform"]
        for found in conn.execute("SELECT id, platform FROM contents")
    }
    gap = timedelta(minutes=settings.sched_min_gap_minutes)

    def has_to_go(key: str) -> bool:
        """A chosen post takes this one's place: its platform's only one, or gap."""
        platform = platform_of[key]
        one_a_day = settings.sched_platform_caps.get(platform) == 1
        when = datetime.fromisoformat(shown[key])
        return any(
            abs(when - datetime.fromisoformat(at)) < gap
            or (one_a_day and slot(shown[key])[0] == slot(at)[0])
            for other, at in chosen.items()
            if platform_of[other] == platform
        )

    shown = {
        key: at
        for key, at in hold["shown"].items()
        if key != moved
        and key in platform_of
        and key not in chosen
        and datetime.fromisoformat(at) > start
        and datetime.fromisoformat(at) < start + timedelta(days=days)
    }
    picks, where = run()
    on_time = {
        k for k, at in chosen.items() if k in where and slot(where[k]) == slot(at)
    }
    free = {key for key in shown if has_to_go(key)}
    kept: set[str] = set()

    def shifted(keys: Iterable[str]) -> set[str]:
        return {
            key
            for key in keys
            if key not in where or slot(where[key]) != slot(shown[key])
        }

    for _ in range(SETTLE_ROUNDS):
        astray = shifted(shown.keys() - free - kept)
        if not astray:
            break
        pin(astray, at=True)
        kept |= astray
        picks, where = run()
        lost = shifted(kept)
        pushed = {
            platform_of[key]
            for key in on_time
            if key not in where or slot(where[key]) != slot(chosen[key])
        }
        lost |= {key for key in kept if platform_of[key] in pushed}
        if lost:
            pin(lost, at=False)
            kept -= lost
            free |= lost
            picks, where = run()
    return {"picks": picks, "kept": {key: shown[key] for key in sorted(kept)}}


def simulate(start: datetime, days: int) -> list[dict[str, Any]]:
    """Step the real selector; run only against a copy (see ``main``)."""
    from autonomedia import scheduler
    from autonomedia.core.database import get_pool
    from autonomedia.scheduler import pins

    picks: list[dict[str, Any]] = []
    now = start
    end = start + timedelta(days=days)
    while now < end:
        view = scheduler.schedule_view(now, mode="dry", open_only=True)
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
    days: int = DEFAULT_DAYS,
    start: datetime | None = None,
    *,
    hold: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Copy the database, run the forecast in a child process, return its picks.

    With ``hold`` (see :func:`settle`) ``kept`` names the posts that got their old
    time as a set one; the caller saves those.
    """
    days = max(1, min(int(days), MAX_DAYS))
    begin = (start or datetime.now(UTC)).replace(second=0, microsecond=0)
    with tempfile.TemporaryDirectory(prefix="autonomedia-forecast-") as folder:
        copy = Path(folder) / "forecast.db"
        await asyncio.to_thread(copy_database, copy)
        env = {**os.environ, "AUTONOMEDIA_DB_PATH": str(copy)}
        env.pop("AUTONOMEDIA_LOG_FILE", None)
        given = json.dumps(hold).encode() if hold else None
        with _beside(Path(folder)):
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "autonomedia.forecast",
                "--start",
                begin.isoformat(),
                "--days",
                str(days),
                *(["--hold"] if hold else []),
                env=env,
                stdin=asyncio.subprocess.PIPE if hold else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out, err = await asyncio.wait_for(
                    process.communicate(given), timeout=FORECAST_TIMEOUT_SECONDS
                )
            finally:
                # Cancelled or timed out: never leave the child running over a
                # temp folder that is about to be removed (audit v2.0 B12).
                if process.returncode is None:
                    process.kill()
                    await process.wait()
    if process.returncode != 0:
        raise RuntimeError(f"forecast failed: {err.decode(errors='replace')[-500:]}")
    answer = json.loads(out)
    return {
        "start": begin.isoformat(),
        "days": days,
        "tick_minutes": int(TICK.total_seconds() // 60),
        "assumes": (
            "the app runs throughout, sessions stay as they are now, "
            "and no new variant is approved"
        ),
        **_switches(),
        "picks": answer["picks"],
        "kept": answer["kept"],
    }


def main(argv: list[str] | None = None) -> None:
    """Child process: forecast against the copy in AUTONOMEDIA_DB_PATH."""
    parser = argparse.ArgumentParser(prog="autonomedia.forecast")
    parser.add_argument("--start", required=True)
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument("--hold", action="store_true", help="read it from stdin")
    args = parser.parse_args(argv)
    if "forecast" not in Path(os.environ.get("AUTONOMEDIA_DB_PATH", "")).name:
        sys.exit("refusing to forecast against anything but a forecast copy")
    from autonomedia.core.database import init_db

    init_db()
    start = datetime.fromisoformat(args.start)
    _leave_out_idle_platforms()
    if args.hold:
        answer = settle(start, args.days, json.load(sys.stdin))
    else:
        answer = {"picks": simulate(start, args.days), "kept": {}}
    json.dump(answer, sys.stdout)


if __name__ == "__main__":
    main()


__all__ = [
    "DEFAULT_DAYS",
    "MAX_DAYS",
    "copy_database",
    "forecast",
    "settle",
    "simulate",
]
