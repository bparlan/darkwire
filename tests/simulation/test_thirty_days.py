"""P5.3: thirty simulated days of the real scheduler (plan §5, "the most
valuable test in the repo").

The fixture mirrors today's library: 28 recurring ideas, 16 RefLink on four
platforms and 12 SelfPromotion on all six. A simulated clock ticks the real
``scheduler.run_tick`` every thirty minutes while the laptop is open, with the
real wake rule in front of it, and the laptop is closed every night, for a
few afternoons and for one whole weekend day. Only the outside world is
simulated: the publisher records a post at the simulated time, and an
"operator" writes and approves fresh variants each morning (or not).

Asserted, when approvals keep up:
* no platform ever exceeds its daily cap in any rolling 24 hours;
* nothing is published outside the posting windows;
* no text is published twice on one platform;
* every recurring idea appears on every targeted platform within 30 days of
  the start and never goes 30 days without appearing there again.
And when approvals stop, the recurring Overdue alert is raised.
"""

from __future__ import annotations

import asyncio
import os
import random
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from autonomedia import refresh, reserve, scheduler, stats
from autonomedia.core import windows
from autonomedia.core.config import CONNECTABLE_PLATFORMS, registry, settings
from autonomedia.core.database import (
    approve_content,
    close_connection,
    get_pool,
    init_db,
    join_campaign,
    save_content,
    set_pinned_at,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING

pytestmark = pytest.mark.simulation

ZONE = "Europe/Athens"
START = datetime(2027, 1, 4, 6, 0, tzinfo=UTC)  # a Monday, 08:00 in Athens
DAYS = 30
# The real loop ticks every minute; thirty minutes keeps two ticks in the
# shortest window (13:00-14:00) and the wake rule (twice the tick) intact.
TICK = timedelta(minutes=30)
REFLINK = ("mastodon", "x", "bluesky", "threads")
# Today's library: the six platforms its ideas target. Farcaster, Nostr and
# Lens (added later) are targeted per idea, so they are not in this fixture.
ALL = tuple(p for p in CONNECTABLE_PLATFORMS if p not in ("farcaster", "nostr", "lens"))
# Idea and content ids feed the seeded turn order, so they come from a seed
# too: every run is the same run. ``SIM_ID_SEED`` replays another world.
ID_SEED = int(os.environ.get("SIM_ID_SEED", "20270104"))


@dataclass
class Run:
    """What the simulated world saw."""

    posts: list[dict[str, Any]] = field(default_factory=list)
    asked: dict[str, datetime] = field(default_factory=dict)
    awake: set[datetime] = field(default_factory=set)
    wakes: int = 0
    ticks: int = 0


@pytest.fixture
def world(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "sim.db"))
    monkeypatch.setenv("POSTING_WINDOWS", windows.DEFAULT)
    monkeypatch.setenv("SCHED_SPREAD_MINUTES", "40")
    monkeypatch.setenv("PUBLISH_ENABLED", "true")
    monkeypatch.setenv("PUBLISH_PLATFORMS", ",".join(ALL))
    monkeypatch.setenv("SCHED_TICK_SECONDS", str(int(TICK.total_seconds())))
    ids = random.Random(ID_SEED)
    monkeypatch.setattr(
        uuid, "uuid4", lambda: uuid.UUID(int=ids.getrandbits(128), version=4)
    )
    init_db()
    # The schedule breaks ties by approval time, which SQLite takes from the real
    # clock: approvals on both sides of a second made every run another run.
    get_pool().execute(
        "CREATE TRIGGER sim_approved AFTER UPDATE OF approved_at ON contents "
        "WHEN NEW.approved_at IS NOT NULL BEGIN UPDATE contents SET approved_at = "
        "datetime('2027-01-01', '+' || NEW.rowid || ' seconds') "
        "WHERE rowid = NEW.rowid; END"
    )
    # This operator keeps spares, unless a test asks for refreshes only (M36S3).
    registry.save({"timezone": ZONE, "variant_reserve": 2})
    _library()
    try:
        yield
    finally:
        close_connection()


def _library() -> None:
    """28 recurring ideas shaped like today's: links, platforms, one draft each."""
    for n in range(28):
        reflink = n < 16
        platforms = REFLINK if reflink else ALL
        idea_id = store_idea(
            f"{'RefLink' if reflink else 'SelfPromotion'} {n:02d}",
            f"Idea {n} body.",
            list(platforms),
            kind=RECURRING,
        )
        get_pool().execute(
            "UPDATE ideas SET link_url = ?, type = ? WHERE id = ?",
            (
                f"https://example.com/{n}",
                "RefLink" if reflink else "SelfPromotion",
                idea_id,
            ),
        )
        get_pool().commit()
        for platform in platforms:
            approve_content(_variant(idea_id, platform))


_written = 0


def _variant(idea_id: str, platform: str, refreshes: str | None = None) -> str:
    """A fresh, unique body: what an approved reserve rewrite would be."""
    global _written
    _written += 1
    body = f"Variant {_written} of {idea_id[:8]} for {platform}."
    return str(
        save_content(idea_id, platform, body, new_line=True, refreshes=refreshes)["id"]
    )


def _operator_reads_refreshes(now: datetime) -> None:
    """Each morning: approve the refreshes written for what returns soon (M36S3)."""
    for row in refresh.due(now):
        for platform, source in row["posted"].items():
            approve_content(_variant(row["idea_id"], platform, source))


def _operator_keeps_up() -> None:
    """Each morning: fill every short pair with approved fresh variants."""
    for short in reserve.needs():
        for _ in range(short["need"]):
            approve_content(_variant(short["idea_id"], short["platform"]))


def _laptop_open(at: datetime, rng: random.Random, closed: set[datetime]) -> bool:
    local = at.astimezone(ZoneInfo(ZONE))
    if local.hour >= 2 and (local.hour, local.minute) < (8, 30):
        return False  # asleep every night 02:00-08:30
    if local.date() == (START + timedelta(days=12)).astimezone(ZoneInfo(ZONE)).date():
        return False  # one whole day away
    return at not in closed


def _closed_afternoons(rng: random.Random) -> set[datetime]:
    """A few seeded afternoons with the lid shut for two to five hours."""
    closed: set[datetime] = set()
    for day in rng.sample(range(DAYS), 6):
        begin = START + timedelta(days=day, hours=rng.randint(5, 9))
        span = timedelta(hours=rng.randint(2, 5))
        at = begin
        while at < begin + span:
            closed.add(at)
            at += TICK
    return closed


def _publisher(run: Run, clock: list[datetime]):
    """Record a post at the simulated time, as a proven publish would."""

    async def publish(content_id: str, trigger: str) -> dict[str, Any]:
        conn = get_pool()
        row = conn.execute(
            "SELECT idea_id, platform, body FROM contents WHERE id = ?", (content_id,)
        ).fetchone()
        conn.execute(
            "INSERT INTO post_history (idea_id, platform, status, content_id, "
            "published_url, last_posted_at) VALUES (?, ?, 'published', ?, ?, ?)",
            (
                row["idea_id"],
                row["platform"],
                content_id,
                f"https://{row['platform']}.example/{content_id}",
                clock[0].isoformat(),
            ),
        )
        conn.commit()
        run.posts.append({**dict(row), "at": clock[0], "content_id": content_id})
        return {"outcome": "published", "content_id": content_id}

    return publish


def _operator_sets_times(run: Run, now: datetime) -> None:
    """Every third morning: two posts get a time the next evening (M40S1).

    More than a day ahead, so the scheduler can keep the platform's daily limit
    free for them."""
    zone = ZoneInfo(ZONE)
    tomorrow = now.astimezone(zone) + timedelta(days=1)
    evening = tomorrow.replace(hour=18, minute=30, second=0)
    view = scheduler.schedule_view(now, health=dict.fromkeys(ALL, True))
    free = [r for r in view["rows"] if not r["published_count"] and not r["pin"]]
    for platform, at in (("x", evening), ("mastodon", evening + timedelta(hours=1))):
        # The one whose rhythm is furthest away: only the set time can bring it.
        row = max(
            (r for r in free if r["platform"] == platform), key=lambda r: r["next_due"]
        )
        set_pinned_at(row["content_id"], at)
        run.asked[row["content_id"]] = at


def simulate(*, keep_up: bool, spares: bool = True, set_times: bool = False) -> Run:
    """Run the real loop rules over 30 simulated days."""
    rng = random.Random(20270104)
    closed = _closed_afternoons(rng)
    run = Run()
    clock = [START]
    publish = _publisher(run, clock)
    health = {platform: True for platform in ALL}
    last_pass: datetime | None = None
    last_morning = None
    end = START + timedelta(days=DAYS)
    while clock[0] < end:
        now = clock[0]
        if _laptop_open(now, rng, closed):
            local_day = now.astimezone(ZoneInfo(ZONE)).date()
            if keep_up and local_day != last_morning:
                if spares:
                    _operator_keeps_up()
                else:
                    _operator_reads_refreshes(now)
                if set_times and (now - START).days % 3 == 0:
                    _operator_sets_times(run, now)
                last_morning = local_day
            if scheduler.woke_from_sleep(last_pass, now):
                run.wakes += 1  # the wake pass publishes nothing (D5)
            else:
                asyncio.run(
                    scheduler.run_tick(
                        mode="live", now=now, health=health, publisher=publish
                    )
                )
                run.ticks += 1
                run.awake.add(now)
            last_pass = now
        clock[0] = now + TICK
    return run


# --- the assertions ---------------------------------------------------------------
def _campaigns_of_two() -> dict[str, str]:
    """Join the own-work ideas in pairs; returns idea → campaign."""
    ids = [
        row["id"]
        for row in get_pool().execute(
            "SELECT id FROM ideas WHERE type = 'SelfPromotion' ORDER BY topic"
        )
    ]
    found = {}
    for pair in zip(ids[::2], ids[1::2], strict=True):
        campaign = join_campaign(list(pair))["id"]
        found |= dict.fromkeys(pair, campaign)
    return found


def _check_turns(run: Run, campaigns: dict[str, str]) -> None:
    """Texts of a campaign alternate per platform; a topic never posts in a row."""
    last: dict[tuple[str, str], str] = {}
    repeats = 0
    turns = 0
    for post in run.posts:
        campaign = campaigns.get(post["idea_id"])
        if campaign is None:
            continue
        key = (campaign, post["platform"])
        if key in last:
            turns += 1
            repeats += last[key] == post["idea_id"]
        last[key] = post["idea_id"]
    assert turns, "no campaign had a second turn"
    assert repeats == 0, f"{repeats} of {turns} turns went to the same text"
    topics = [campaigns.get(post["idea_id"], post["idea_id"]) for post in run.posts]
    in_a_row = sum(a == b for a, b in zip(topics, topics[1:], strict=False))
    assert in_a_row == 0, f"{in_a_row} times one topic posted twice in a row"


@pytest.mark.parametrize("world_of", ["reserve", "refresh", "campaigns", "times"])
def test_thirty_days_with_approvals_keeping_up(world, world_of):
    spares = world_of != "refresh"
    if not spares:
        registry.save({"variant_reserve": 0})
    campaigns = _campaigns_of_two() if world_of == "campaigns" else {}
    run = simulate(keep_up=True, spares=spares, set_times=world_of == "times")
    caps = settings.sched_platform_caps

    assert run.posts, "the scheduler never published"
    if campaigns:
        _check_turns(run, campaigns)
    if world_of == "times":
        went = {post["content_id"]: post["at"] for post in run.posts}
        assert len(run.asked) >= 2 * DAYS // 3 - 2
        late = [at for c, at in run.asked.items() if went.get(c) != at]
        assert late, "no set time fell into an afternoon with the lid shut"
        assert not run.awake.intersection(late), "a set time was not kept"
    assert run.wakes >= DAYS  # every night, the afternoons, the day away

    # Caps: no rolling 24 hours ever holds more than the platform's cap.
    by_platform: dict[str, list[datetime]] = defaultdict(list)
    for post in run.posts:
        by_platform[post["platform"]].append(post["at"])
    for platform, times in by_platform.items():
        for at in times:
            window = [t for t in times if at - timedelta(hours=24) < t <= at]
            assert len(window) <= caps[platform], (platform, at, len(window))

    # Windows: every post went out inside one.
    for post in run.posts:
        state = windows.state(post["at"], windows.DEFAULT, ZONE)
        assert state["open"], f"{post['platform']} posted at {post['at']} outside"

    # No duplicate text per platform.
    for platform in ALL:
        bodies = [p["body"] for p in run.posts if p["platform"] == platform]
        assert len(bodies) == len(set(bodies)), platform

    # Recurring: every pair shown within 30 days, and no gap of 30 days or more.
    # An idea the operator moved is left out: its link was just used at a time
    # they chose, so its other platforms wait for it.
    moved = {post["idea_id"] for post in run.posts if post["content_id"] in run.asked}
    seen: dict[tuple[str, str], list[datetime]] = defaultdict(list)
    for post in run.posts:
        seen[(post["idea_id"], post["platform"])].append(post["at"])
    pairs = (
        get_pool()
        .execute(
            "SELECT i.id, t.value AS platform FROM ideas i, json_each(i.platforms) t"
        )
        .fetchall()
    )
    assert len(pairs) == 16 * 4 + 12 * len(ALL)
    end = START + timedelta(days=DAYS)
    for pair in pairs:
        if pair["id"] in moved:
            continue
        times = sorted(seen[(pair["id"], pair["platform"])])
        assert times, f"{pair['platform']} never showed {pair['id']}"
        marks = [START, *times, end]
        longest = max(b - a for a, b in zip(marks, marks[1:], strict=False))
        assert longest < timedelta(days=30), (pair["platform"], pair["id"], longest)

    # And the schedule keeps the promise past the end: every pair's next
    # variant comes due before its 30 days run out (no cadence outruns it).
    # Set times cost a full platform (LinkedIn: 28 texts, one post a day) up to
    # one of its posting days.
    promise = timedelta(days=31 if world_of == "times" else 30)
    view = scheduler.schedule_view(end, health={p: True for p in ALL})
    for row in view["rows"]:
        if row["content_state"] in ("approved", "eligible"):
            times = seen[(row["idea_id"], row["platform"])]
            if times and row["idea_id"] not in moved:
                due = datetime.fromisoformat(row["next_due"])
                assert due - max(times) < promise, (
                    row["platform"],
                    row["idea_id"],
                    due - max(times),
                )

    # And the rail agrees: nothing overdue at the end.
    payload = stats.collect(days=DAYS, now=end)
    overdue = [row["idea_id"] for row in payload["recurring"]["overdue"]]
    assert set(overdue) <= moved


def test_the_overdue_alert_is_raised_when_approvals_stop(world):
    simulate(keep_up=False)  # one approved variant per pair, never refilled
    end = START + timedelta(days=DAYS + 15)
    overdue = stats.collect(days=DAYS, now=end)["recurring"]["overdue"]
    counts = stats.rail_counts(stats.collect(days=1, now=end))
    assert overdue, "no recurring pair was flagged overdue"
    assert counts["recurring_overdue"] > 0
