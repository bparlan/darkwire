"""M47: an idea covers its whole interval, and several ideas share the days.

The real ``scheduler.run_tick`` over 28 simulated days, one tick an hour while
the computer is open, with every draft approved on the first day.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from autonomedia import scheduler, stats
from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.core.database import approve_content, get_pool, store_idea
from autonomedia.core.idea_kind import RECURRING
from tests.simulation import test_thirty_days as sim
from tests.simulation.test_thirty_days import world  # noqa: F401 - a fixture

pytestmark = pytest.mark.simulation

CYCLE = 28
ZONE = ZoneInfo(sim.ZONE)


def _ideas(count: int, platforms: list[str], *, links: bool, every: int) -> None:
    conn = get_pool()
    conn.execute("DELETE FROM contents")
    conn.execute("DELETE FROM ideas")
    conn.commit()
    for n in range(count):
        idea_id = store_idea(f"Idea {n}", f"Words {n}.", platforms, kind=RECURRING)
        conn.execute(
            "UPDATE ideas SET link_url = ?, cooldown_hours = ?, max_gap_days = ? "
            "WHERE id = ?",
            (
                f"https://example.com/{n}" if links else None,
                every * 24,
                every + 14,
                idea_id,
            ),
        )
        conn.commit()
        for platform in platforms:
            approve_content(sim._variant(idea_id, platform))
    # The fixture approves on 1 January; the clock starts on the 4th.


def _days(
    monkeypatch, count: int, networks: int, *, links=False, every=CYCLE, length=CYCLE
) -> str:
    """The number of posts on each day, ``.`` for none."""
    platforms = list(CONNECTABLE_PLATFORMS)[:networks]
    monkeypatch.setenv("PUBLISH_PLATFORMS", ",".join(platforms))
    _ideas(count, platforms, links=links, every=every)
    run, clock = sim.Run(), [sim.START]
    publish = sim._publisher(run, clock)
    health = dict.fromkeys(platforms, True)
    morning = None
    while clock[0] < sim.START + timedelta(days=length):
        now = clock[0]
        local = now.astimezone(ZONE)
        if local.hour >= 8:
            if local.date() != morning:
                sim._operator_keeps_up()
                morning = local.date()
                assert stats.collect(now=now)["recurring"]["overdue"] == []
            asyncio.run(
                scheduler.run_tick(
                    mode="live", now=now, health=health, publisher=publish
                )
            )
        clock[0] = now + timedelta(hours=1)
    first = sim.START.astimezone(ZONE).date()
    posts = Counter((p["at"].astimezone(ZONE).date() - first).days for p in run.posts)
    return "".join(str(posts[day] or ".") for day in range(length))


def _quiet(days: str) -> int:
    return max((len(part) for part in re.findall(r"\.+", days)), default=0)


@pytest.mark.parametrize("links", [False, True], ids=["plain", "links"])
def test_one_idea_covers_its_whole_interval(world, monkeypatch, links):  # noqa: F811
    days = _days(monkeypatch, 1, 9, links=links)
    assert _quiet(days) <= 5, days
    assert set(days) <= {".", "1"}, days


@pytest.mark.parametrize(
    ("networks", "links", "least"), [(9, False, 24), (9, True, 24), (5, False, 13)]
)
def test_three_ideas_share_the_days(world, monkeypatch, networks, links, least):  # noqa: F811
    days = _days(monkeypatch, 3, networks, links=links)
    assert CYCLE - days.count(".") >= least, days
    assert set(days) <= {".", "1", "2"}, days


def test_a_chosen_interval_stays_and_the_days_stay_even(world, monkeypatch):  # noqa: F811
    days = _days(monkeypatch, 1, 5, length=3 * CYCLE)
    assert _quiet(days) <= 7, days
    assert len(days) - days.count(".") >= 14, days


def test_a_long_interval_is_everywhere_after_four_weeks(world, monkeypatch):  # noqa: F811
    days = _days(monkeypatch, 1, 9, every=56)
    assert len(days) - days.count(".") == 9, days
