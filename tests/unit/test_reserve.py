"""P4.1: the rewrite reserve, its variant lines and the job queue under it.

* Variant lines (schema v5): an edit continues one variant and revokes only
  its line; a reserve rewrite starts a new line and revokes nothing.
* Jobs (schema v6): one active job per (kind, key), retries with backoff,
  ``job.failed`` after the last attempt, crash recovery.
* The reserve: which recurring pairs are short, planning, the rate limit,
  the handler (stubbed model) and every surface.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import reserve, worker
from autonomedia.ai import freellmapi
from autonomedia.content import drafts
from autonomedia.core import events, jobs, migrations
from autonomedia.core.config import CONNECTABLE_PLATFORMS, registry
from autonomedia.core.database import (
    approve_content,
    archive_idea,
    claim_content_for_publish,
    close_connection,
    finish_publish_attempt,
    get_content,
    get_pool,
    init_db,
    pause_idea,
    save_content,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.core.status import PUBLISHED
from autonomedia.scheduler import schedule_view
from autonomedia.web.main import app


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "reserve.db"))
    monkeypatch.setenv("PUBLISH_PLATFORMS", ",".join(CONNECTABLE_PLATFORMS))
    init_db()
    registry.save({"variant_reserve": 2})
    try:
        yield
    finally:
        close_connection()


@pytest.fixture
def model_on(monkeypatch):
    """The gateway counts as configured; no network call is ever made."""
    monkeypatch.setattr(reserve, "model_enabled", lambda: True)


def recurring(platforms=("mastodon",)) -> str:
    return store_idea("Ref", "Base content.", list(platforms), kind=RECURRING)


def publish(content_id: str) -> None:
    approve_content(content_id)
    attempt_id = claim_content_for_publish(content_id)
    assert attempt_id is not None
    finish_publish_attempt(attempt_id, content_id, PUBLISHED, url="https://m/@o/1")


def test_a_platform_that_is_turned_off_needs_no_reserve(db):
    recurring(("mastodon", "lens"))
    assert {row["platform"] for row in reserve.needs()} == {"mastodon", "lens"}

    registry.switch_platform("lens", False)

    assert {row["platform"] for row in reserve.needs()} == {"mastodon"}


# --- variant lines ---------------------------------------------------------------
def test_an_edit_continues_one_line_and_a_new_line_revokes_nothing(db):
    idea_id = recurring()
    first = save_content(idea_id, "mastodon", "First.")["id"]
    approve_content(first)
    second = save_content(idea_id, "mastodon", "Second.", new_line=True)["id"]
    approve_content(second)

    edited = save_content(idea_id, "mastodon", "First, edited.", replaces=first)["id"]

    assert get_content(first)["approved_at"] is None
    assert get_content(first)["is_latest"] is False
    assert get_content(second)["approved_at"] is not None  # another line
    assert get_content(second)["is_latest"] is True
    assert get_content(edited)["is_latest"] is True


def test_an_edit_without_a_target_continues_the_newest_live_line(db):
    idea_id = recurring()
    first = save_content(idea_id, "mastodon", "First.")["id"]
    second = save_content(idea_id, "mastodon", "Second.")["id"]
    assert get_content(first)["is_latest"] is False
    assert get_content(second)["is_latest"] is True


def test_an_edit_must_name_a_draft_of_the_same_pair(db):
    idea_id = recurring(("mastodon", "bluesky"))
    other = save_content(idea_id, "bluesky", "Other.")["id"]
    with pytest.raises(ValueError, match="is not a draft of"):
        save_content(idea_id, "mastodon", "Body.", replaces=other)


def test_the_queue_never_holds_a_superseded_approved_row(db):
    idea_id = recurring()
    first = save_content(idea_id, "mastodon", "First.")["id"]
    second = save_content(idea_id, "mastodon", "Second.")["id"]
    get_pool().execute(
        "UPDATE contents SET approved_at = CURRENT_TIMESTAMP WHERE id = ?", (first,)
    )
    get_pool().commit()
    approve_content(second)

    ids = {row["content_id"] for row in schedule_view(check_session=False)["rows"]}

    assert ids == {second}


def test_v5_links_each_existing_spec_to_the_one_before_it(db):
    idea_id = recurring()
    rows = [save_content(idea_id, "mastodon", f"Body {n}.") for n in range(3)]
    conn = get_pool()
    conn.execute("DROP INDEX ux_contents_replaces")
    conn.execute("ALTER TABLE contents DROP COLUMN replaces")
    conn.execute("PRAGMA user_version = 4")
    conn.commit()

    migrations.migrate(conn)

    links = dict(conn.execute("SELECT spec_id, replaces FROM contents").fetchall())
    assert links == {"v1": None, "v2": rows[0]["id"], "v3": rows[1]["id"]}


# --- jobs ------------------------------------------------------------------------
def test_one_active_job_per_kind_and_key(db):
    assert jobs.enqueue("rewrite", "a:x") is not None
    assert jobs.enqueue("rewrite", "a:x") is None
    job = jobs.claim_next("rewrite")
    assert job is not None and job["attempts"] == 1
    jobs.finish(job["id"])
    assert jobs.enqueue("rewrite", "a:x") is not None  # done frees the key


def test_a_failing_job_backs_off_then_gives_up_with_an_event(db):
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    jobs.enqueue("rewrite", "a:x", now=now)
    for attempt in range(1, jobs.MAX_ATTEMPTS + 1):
        job = jobs.claim_next("rewrite", now=now)
        assert job is not None, attempt
        status = jobs.fail(job["id"], "boom", now=now)
        if attempt < jobs.MAX_ATTEMPTS:
            assert status == jobs.QUEUED
            assert jobs.claim_next("rewrite", now=now) is None  # backing off
            now += timedelta(hours=2)
    assert status == jobs.FAILED
    assert events.latest("job.failed")["data"]["attempts"] == jobs.MAX_ATTEMPTS


def test_a_job_a_crash_left_running_is_queued_again(db):
    jobs.enqueue("rewrite", "a:x")
    assert jobs.claim_next("rewrite") is not None
    assert jobs.recover() == 1
    assert jobs.claim_next("rewrite") is not None


def test_a_job_that_keeps_crashing_fails_instead_of_looping(db):
    """Audit v2.0 B13: recover gives up after MAX_ATTEMPTS."""
    jobs.enqueue("rewrite", "a:x")
    for _ in range(jobs.MAX_ATTEMPTS):
        assert jobs.claim_next("rewrite") is not None
        jobs.recover()  # a crash left it running
    assert jobs.claim_next("rewrite") is None
    assert jobs.active("rewrite") == []


async def test_a_failed_finish_is_queued_again_next_cycle(db, monkeypatch):
    """Audit v2.0 B13: a job never stays ``running`` until the next restart."""
    calls: list[str] = []

    async def handle(job):
        calls.append(job["key"])
        return {}

    def broken_finish(_job_id, **_):
        raise sqlite3.OperationalError("database is locked")

    kind = worker.JobKind(lambda: None, lambda: True, handle)
    monkeypatch.setattr(worker, "KINDS", {"rewrite": kind})
    monkeypatch.setattr(worker.jobs, "finish", broken_finish)
    jobs.enqueue("rewrite", "a:x")

    await worker.run_cycle()  # handled, but the finish failed
    [left] = jobs.active("rewrite")
    assert left["status"] == "running"
    monkeypatch.undo()
    monkeypatch.setattr(worker, "KINDS", {"rewrite": kind})

    await worker.run_cycle()  # re-queued at the start, then run again
    assert calls == ["a:x", "a:x"]


async def test_wake_from_another_thread_sets_the_event_on_its_loop():
    """Audit v2.0 B16: sync routes call ``wake`` from a threadpool thread."""
    import asyncio

    stop = asyncio.Event()
    monkey_kinds: dict = {}
    original = worker.KINDS
    worker.KINDS = monkey_kinds
    try:
        task = asyncio.create_task(worker.run_worker(stop, interval=60))
        for _ in range(100):  # let the worker start and publish its event
            if worker._wake is not None:
                break
            await asyncio.sleep(0)
        await asyncio.to_thread(worker.wake)
        await asyncio.wait_for(worker._wake.wait(), timeout=1)
        stop.set()
        worker.wake()
        await asyncio.wait_for(task, timeout=2)
    finally:
        worker.KINDS = original


# --- what is short ---------------------------------------------------------------
def test_needs_counts_live_unpublished_variants_of_recurring_targets(db):
    idea_id = recurring(("mastodon", "bluesky"))
    spent = save_content(idea_id, "mastodon", "Spent.")["id"]
    publish(spent)
    save_content(idea_id, "mastodon", "Fresh.", new_line=True)
    save_content(idea_id, "bluesky", "One.")
    save_content(idea_id, "bluesky", "One, edited.")  # replaces: still one live
    store_idea("Plain", "Base.", ["mastodon"])  # one-shot: never in the reserve

    short = {(r["platform"], r["have"], r["need"]) for r in reserve.needs()}

    assert short == {("mastodon", 1, 1), ("bluesky", 1, 1)}


def test_paused_archived_and_full_ideas_need_nothing(db):
    paused = recurring()
    pause_idea(paused)
    archived = recurring()
    archive_idea(archived)
    full = recurring()
    save_content(full, "mastodon", "A.")
    save_content(full, "mastodon", "B.", new_line=True)
    assert reserve.needs() == []
    registry.save({"variant_reserve": 0})
    assert reserve.needs() == []


# --- planning, gate and handler --------------------------------------------------
def test_plan_waits_for_the_model_then_queues_one_job_per_short_pair(db, monkeypatch):
    recurring(("mastodon", "bluesky"))
    assert reserve.plan()["reason"].startswith("model rewrites are off")

    monkeypatch.setattr(reserve, "model_enabled", lambda: True)
    assert reserve.plan() == {"queued": 2, "short": 2, "reason": None}
    assert reserve.plan()["queued"] == 0  # already queued
    assert {job["key"].split(":")[1] for job in jobs.active("rewrite")} == {
        "mastodon",
        "bluesky",
    }


def test_the_gate_closes_at_the_hourly_rate(db, model_on):
    registry.save({"rewrite_per_hour": 2})
    assert reserve.ready()
    for _ in range(2):
        events.record("rewrite.generated", platform="mastodon")
    assert not reserve.ready()


def _stub_model(monkeypatch, texts):
    """Answer each rewrite with the next text, as the gateway would."""
    seen: list[list[str] | None] = []
    answers = iter(texts)

    async def rewrite(platform, content, **kwargs):
        seen.append(kwargs.get("avoid"))
        return freellmapi.Rewrite(next(answers), freellmapi.GATEWAY_PROVIDER, "m1")

    monkeypatch.setattr(drafts, "rewrite_for_platform", rewrite)
    return seen


async def test_handle_writes_a_fresh_variant_worded_unlike_earlier_posts(
    db, model_on, monkeypatch
):
    idea_id = recurring()
    current = save_content(idea_id, "mastodon", "The current post.")["id"]
    approve_content(current)
    seen = _stub_model(monkeypatch, ["A fresh angle on the idea."])
    reserve.plan()
    job = jobs.claim_next("rewrite")

    result = await reserve.handle(job)

    row = get_content(result["content_id"])
    assert row["body"].startswith("A fresh angle on the idea")
    assert (row["provider"], row["approved_at"], row["is_latest"]) == (
        "freellmapi",
        None,
        True,
    )
    assert get_content(current)["approved_at"] is not None  # untouched
    assert seen == [["The current post."]]
    assert events.latest("rewrite.generated")["content_id"] == row["id"]


async def test_handle_skips_a_pair_that_filled_up_meanwhile(db, model_on):
    idea_id = recurring()
    reserve.plan()
    job = jobs.claim_next("rewrite")
    save_content(idea_id, "mastodon", "A.")
    save_content(idea_id, "mastodon", "B.", new_line=True)

    assert await reserve.handle(job) == {"skipped": "no longer short"}


async def test_a_variant_the_model_did_not_write_is_refused_and_recorded(
    db, model_on, monkeypatch
):
    recurring()

    async def template(platform, content, **kwargs):
        return freellmapi.Rewrite(content, freellmapi.TEMPLATE_PROVIDER, "v1")

    monkeypatch.setattr(drafts, "rewrite_for_platform", template)
    reserve.plan()
    job = jobs.claim_next("rewrite")

    with pytest.raises(drafts.VariantUnavailable):
        await reserve.handle(job)

    assert get_pool().execute("SELECT COUNT(*) FROM contents").fetchone()[0] == 0
    assert "did not write" in events.latest("rewrite.failed")["data"]["error"]


async def test_the_worker_runs_due_jobs_and_retries_a_failure(
    db, model_on, monkeypatch
):
    recurring(("mastodon", "bluesky"))
    texts = iter(["Variant one.", "Variant two.", "Variant three."])

    async def rewrite(platform, content, **kwargs):
        if platform == "bluesky":
            raise freellmapi.RewriteError("gateway down")
        return freellmapi.Rewrite(next(texts), freellmapi.GATEWAY_PROVIDER, "m1")

    monkeypatch.setattr(drafts, "rewrite_for_platform", rewrite)
    registry.save({"questions_enabled": False})  # it is due only after 17:00

    # One job per pair per cycle: the planner queues the next one next cycle.
    # mastodon written, bluesky failed, and the first confidence band sync (M31S1)
    assert await worker.run_cycle() == 3
    assert await worker.run_cycle() == 1  # mastodon again; bluesky backs off
    assert await worker.run_cycle() == 0  # mastodon full; bluesky still waiting

    bodies = [
        r[0] for r in get_pool().execute("SELECT body FROM contents ORDER BY spec_id")
    ]
    assert [b.split("\n")[0] for b in bodies] == ["Variant one.", "Variant two."]
    (waiting,) = jobs.active("rewrite")
    assert waiting["key"].endswith(":bluesky") and waiting["last_error"]


# --- the prompt ------------------------------------------------------------------
def test_the_prompt_asks_for_a_fresh_variant_against_earlier_posts():
    prompt = freellmapi._prompt(
        "mastodon", "T", "Notes", avoid=["Old one.", "Old two."]
    )
    assert "Write a fresh variant" in prompt
    assert "Old one.\n---\nOld two." in prompt
    assert "fresh variant" not in freellmapi._prompt("mastodon", "T", "Notes")


# --- surfaces --------------------------------------------------------------------
def test_the_api_and_rail_report_the_reserve(db):
    recurring(("mastodon", "bluesky"))
    client = TestClient(app)

    state = client.get("/api/reserve").json()
    rail_counts = client.get("/api/rail").json()["counts"]

    assert (state["reserve"], state["missing"], len(state["short"])) == (2, 4, 2)
    assert state["paused_reason"].startswith("model rewrites are off")
    assert rail_counts["reserve_missing"] == 4


def test_the_cli_prints_the_reserve(db, capsys, monkeypatch):
    from autonomedia.cli import main as cli_main
    from autonomedia.cli.main import main

    # main() reads the operator's .env into the environment; keep it out.
    monkeypatch.setattr(cli_main, "load_settings", lambda: None)
    recurring()

    main(["reserve"])
    main(["reserve", "--json"])

    out = capsys.readouterr().out
    assert "missing 2 variant(s) over 1 pair(s)" in out
    assert "paused: model rewrites are off" in out
    assert json.loads(out[out.index("{") :])["missing"] == 2


def test_the_edit_route_continues_the_named_variant(db):
    idea_id = recurring()
    first = save_content(idea_id, "mastodon", "First.")["id"]
    second = save_content(idea_id, "mastodon", "Second.", new_line=True)["id"]
    approve_content(second)
    client = TestClient(app)

    edited = client.put(
        f"/api/contents/{idea_id}/mastodon", json={"body": "First!", "replaces": first}
    )
    bad = client.put(
        f"/api/contents/{idea_id}/mastodon", json={"body": "X", "replaces": "nope"}
    )

    assert edited.status_code == 200
    assert get_content(first)["is_latest"] is False
    assert get_content(second)["approved_at"] is not None
    assert bad.status_code == 422


def test_needs_for_one_idea_matches_the_full_list(db):
    first = recurring(("mastodon", "bluesky"))
    second = recurring(("mastodon",))
    save_content(first, "mastodon", "One variant.")

    everything = reserve.needs()
    for idea_id in (first, second):
        assert reserve.needs(idea_id) == [
            row for row in everything if row["idea_id"] == idea_id
        ]
    assert reserve._still_short(first, "bluesky")
