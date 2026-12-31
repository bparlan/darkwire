"""M36S3: one refreshed text shortly before an idea returns.

* Due: only pairs that posted, return within the lead time and have no other
  text; platforms of a size returning soon after share it.
* One refresh per posted draft: dropped, it is not written again.
* It is stored only when every platform's post passes the checks.
* No bulk or automatic approval takes it.
* A text that went out before waits 60 days, and never repeats on X.
* ``keep`` uses the old text instead; undo takes that back.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions, refresh, reserve, review, review_steps, worker
from autonomedia.actions import ActionError
from autonomedia.ai.freellmapi import Rewrite, RewriteError
from autonomedia.content import texts
from autonomedia.content.changes import changed_words
from autonomedia.core import events, jobs
from autonomedia.core.config import registry
from autonomedia.core.database import (
    approve_content,
    approve_latest_contents_for_idea,
    claim_content_for_publish,
    close_connection,
    get_content,
    get_idea,
    get_pool,
    init_db,
    list_contents,
    mark_auto_approved,
    pause_idea,
    save_content,
    store_idea,
)
from autonomedia.rail import rail_payload
from autonomedia.scheduler import schedule_view
from autonomedia.scheduler.view import NO_REUSE_REASON, REUSE_REASON
from autonomedia.web.main import app

LINK = "https://start.example.com/page"
ON = ["mastodon", "x", "bluesky", "linkedin"]
REST_DAYS = 28
OLD = "How I map my work and interests over the years."
NEW = "Every project I care about sits on one page now."


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "refresh.db"))
    init_db()
    registry.save({"publishable_platforms": ON})
    try:
        yield
    finally:
        close_connection()


@pytest.fixture
def model(monkeypatch):
    """A stand-in writer; ``replies`` are given in turn, the last one again."""
    monkeypatch.setattr(refresh, "model_enabled", lambda: True)
    state: dict = {"asked": [], "replies": [NEW]}

    async def fake(size, platforms, content, *, avoid=None, **_rest):
        turn = len(state["asked"])
        state["asked"].append({"size": size, "platforms": platforms, "avoid": avoid})
        reply = state["replies"][min(turn, len(state["replies"]) - 1)]
        if isinstance(reply, Exception):
            raise reply
        return Rewrite(reply, "freellmapi", "m")

    monkeypatch.setattr(texts, "rewrite_shared", fake)
    return state


def idea(platforms=("mastodon", "x"), kind: str = "recurring", **columns) -> str:
    idea_id = store_idea("Topic", "My own words.", list(platforms), kind=kind)
    values = {"link_url": LINK, "cooldown_hours": REST_DAYS * 24, "max_gap_days": 45}
    for name, value in (values | columns).items():
        get_pool().execute(
            f"UPDATE ideas SET {name} = ? WHERE id = ?", (value, idea_id)
        )
    get_pool().commit()
    return idea_id


def posted(idea_id: str, platform: str, days_ago: float, text: str = OLD) -> str:
    """A draft that went out ``days_ago``; returns its id."""
    content_id = save_content(idea_id, platform, f"{text}\n{LINK}", new_line=True)["id"]
    approve_content(content_id)
    at = datetime.now(UTC) - timedelta(days=days_ago)
    get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, content_id, "
        "last_posted_at) VALUES (?, ?, 'published', ?, ?)",
        (idea_id, platform, content_id, at.isoformat()),
    )
    get_pool().commit()
    return content_id


def waiting(idea_id: str) -> dict[str, dict]:
    return {
        row["platform"]: row
        for row in list_contents(latest_only=True, limit=None)
        if row["idea_id"] == idea_id and row["refreshes"] and not row["rejected_at"]
    }


async def write() -> dict:
    refresh.plan()
    job = jobs.claim_next(refresh.JOB_KIND)
    assert job is not None
    result = await refresh.handle(job)
    jobs.finish(job["id"])
    return result


# --- when ------------------------------------------------------------------------
def test_a_refresh_is_due_a_few_days_before_the_return_and_not_earlier():
    early = idea()
    posted(early, "mastodon", REST_DAYS - 6)
    soon = idea()
    source = posted(soon, "mastodon", REST_DAYS - 3)

    (row,) = refresh.due()

    assert (row["idea_id"], row["size"]) == (soon, "short")
    assert row["posted"] == {"mastodon": source}  # X never posted: not a return
    registry.save({"refresh_lead_days": 0})
    assert refresh.due() == []


def test_platforms_returning_soon_after_share_the_text_by_size():
    idea_id = idea(("mastodon", "x", "bluesky", "linkedin"))
    first = posted(idea_id, "mastodon", REST_DAYS)
    second = posted(idea_id, "x", REST_DAYS - 12)
    third = posted(idea_id, "bluesky", 1)  # M47: one text serves the whole round
    long = posted(idea_id, "linkedin", REST_DAYS)

    found = {row["size"]: row["posted"] for row in refresh.due()}

    assert found == {
        "short": {"mastodon": first, "x": second, "bluesky": third},
        "long": {"linkedin": long},
    }


@pytest.mark.parametrize("case", ["one_shot", "paused", "off", "waits", "ended"])
def test_a_pair_that_does_not_return_or_has_a_text_needs_none(case):
    kind = "one_shot" if case == "one_shot" else "recurring"
    limits = {"lifetime_days": 10} if case == "ended" else {}
    idea_id = idea(("mastodon",), kind=kind, **limits)
    posted(idea_id, "mastodon", REST_DAYS)
    if case == "paused":
        pause_idea(idea_id)
    if case == "off":
        registry.save({"publishable_platforms": ["x"]})
    if case == "waits":
        save_content(idea_id, "mastodon", "Mine.", new_line=True)
    assert refresh.due() == []


# --- writing ---------------------------------------------------------------------
async def test_one_text_waits_for_every_platform_and_the_posts_stay(model):
    idea_id = idea()
    sources = {name: posted(idea_id, name, REST_DAYS) for name in ("mastodon", "x")}

    result = await write()

    assert result["drafts"] == 2 and len(model["asked"]) == 1
    assert OLD in model["asked"][0]["avoid"][0]
    rows = waiting(idea_id)
    assert {name: row["refreshes"] for name, row in rows.items()} == sources
    assert len({row["text_id"] for row in rows.values()}) == 1
    for row in rows.values():
        assert row["body"].startswith(NEW[:20]) and LINK in row["body"]
        assert not row["approved_at"] and row["origin"] == "reserve"
    assert all(get_content(key)["is_latest"] for key in sources.values())
    assert events.latest("refresh.written")["data"]["size"] == "short"
    assert refresh.plan()["due"] == 0


async def test_a_dropped_refresh_is_not_written_again(model):
    idea_id = idea(("mastodon",))
    posted(idea_id, "mastodon", 90)
    await write()
    review_steps.decide(idea_id, [], [waiting(idea_id)["mastodon"]["id"]])
    assert refresh.due() == []

    # A new post, a new return: the second one comes after 45 - 3 days.
    posted(idea_id, "mastodon", 40, "Something I wrote by hand meanwhile.")
    assert len(refresh.due()) == 1


async def test_a_text_like_an_earlier_one_is_refused_for_all_and_tried_again(model):
    idea_id = idea()
    posted(idea_id, "mastodon", REST_DAYS)
    posted(idea_id, "x", REST_DAYS, "Quite another wording went out on this one.")
    model["replies"] = [OLD, NEW]
    refresh.plan()
    job = jobs.claim_next(refresh.JOB_KIND)

    with pytest.raises(texts.drafts.VariantRejected, match="fresh"):
        await refresh.handle(job)

    assert waiting(idea_id) == {}  # not on X either: one text, or none
    assert get_pool().execute("SELECT COUNT(*) FROM texts").fetchone()[0] == 0
    assert "fresh" in events.latest("refresh.failed")["data"]["error"]
    assert reserve.calls_last_hour() == 1  # both jobs share the hourly limit
    problems = [row["kind"] for row in rail_payload()["incidents"]]
    assert problems == ["refresh.failed"]
    assert (await refresh.handle(job))["drafts"] == 2
    assert rail_payload()["incidents"] == []  # it repaired itself


async def test_after_giving_up_it_waits_a_day(model):
    idea_id = idea(("mastodon",))
    posted(idea_id, "mastodon", REST_DAYS)
    model["replies"] = [RewriteError("no text")]
    now = datetime.now(UTC)
    refresh.plan()
    for _ in range(jobs.MAX_ATTEMPTS):
        now += timedelta(hours=1)
        job = jobs.claim_next(refresh.JOB_KIND, now=now)
        with pytest.raises(RewriteError):
            await refresh.handle(job)
        jobs.fail(job["id"], "no text", now=now)

    assert refresh.plan() == {"queued": 0, "due": 1, "reason": None}
    get_pool().execute("UPDATE jobs SET finished_at = '2020-01-01T00:00:00+00:00'")
    get_pool().commit()
    assert refresh.plan()["queued"] == 1


async def test_the_worker_writes_it_and_needs_the_model(model, monkeypatch):
    idea_id = idea(("mastodon",))
    posted(idea_id, "mastodon", REST_DAYS)
    monkeypatch.setattr(refresh, "model_enabled", lambda: False)
    await worker.run_cycle()
    assert waiting(idea_id) == {}
    state = actions.run("refresh.status", {}, origin="agent")
    assert state["paused_reason"].startswith("model rewrites") and state["due"]

    monkeypatch.setattr(refresh, "model_enabled", lambda: True)
    await worker.run_cycle()
    assert set(waiting(idea_id)) == {"mastodon"}


# --- nobody else approves it -----------------------------------------------------
async def test_no_bulk_or_automatic_approval_takes_a_refresh(model):
    idea_id = idea(("mastodon",))
    posted(idea_id, "mastodon", REST_DAYS)
    await write()
    row = waiting(idea_id)["mastodon"]

    passing = review.approve_passing(idea_id)
    assert passing["approved"] == []
    assert passing["skipped"][0]["reason"] == review.REFRESH_NEEDS_A_LOOK
    assert approve_latest_contents_for_idea(idea_id)["approved"] == []
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert mark_auto_approved(row["id"], later) is None

    edited = save_content(
        idea_id,
        "mastodon",
        f"Better. {LINK}",
        provider="freellmapi",
        replaces=row["id"],
    )
    assert get_content(edited["id"])["refreshes"] == row["refreshes"]
    assert review.approve_passing(idea_id)["approved"] == []
    assert review_steps.decide(idea_id, [edited["id"]])["approved"] == [edited["id"]]


# --- the same text again ---------------------------------------------------------
def _blocks(content_id: str, **ahead) -> tuple[list[str], str]:
    view = schedule_view(datetime.now(UTC) + timedelta(**ahead), check_session=False)
    row = next(row for row in view["rows"] if row["content_id"] == content_id)
    return row["blocks"], row["next_due"]


def test_a_repeated_text_waits_sixty_days_and_never_goes_to_x_again():
    idea_id = idea()
    posted(idea_id, "mastodon", 40)
    posted(idea_id, "x", 400)
    again = {}
    for name in ("mastodon", "x"):
        row = save_content(idea_id, name, f"{OLD}\n{LINK}", new_line=True)
        approve_content(row["id"])
        again[name] = row["id"]

    blocks, next_due = _blocks(again["mastodon"])
    assert REUSE_REASON in blocks
    left = datetime.fromisoformat(next_due) - datetime.now(UTC)
    assert timedelta(days=19) < left < timedelta(days=21)
    assert REUSE_REASON not in _blocks(again["mastodon"], days=21)[0]
    assert NO_REUSE_REASON in _blocks(again["x"])[0]

    other = save_content(idea_id, "mastodon", f"{NEW} {LINK}", new_line=True)["id"]
    approve_content(other)
    assert REUSE_REASON not in _blocks(other)[0]


@pytest.mark.parametrize(
    ("again", "held"),
    [
        (f"{OLD}  #ad\n\n{LINK}", True),
        (OLD.replace("interests", "inter ests").upper() + f" {LINK}", True),
        (f"{OLD} #advice {LINK}", False),  # another tag, not the label
        (f"{OLD} Take a look. {LINK}", False),
    ],
)
def test_the_same_words_are_the_same_text(again, held):
    idea_id = idea()
    posted(idea_id, "mastodon", 40)
    row = save_content(idea_id, "mastodon", again, new_line=True)
    approve_content(row["id"])
    assert (REUSE_REASON in _blocks(row["id"])[0]) is held


async def test_keeping_the_old_text_and_undoing_it(model):
    idea_id = idea()
    source = posted(idea_id, "mastodon", REST_DAYS)
    posted(idea_id, "x", REST_DAYS)
    await write()
    rows = waiting(idea_id)
    (step,) = review_steps.steps()
    drafts = {d["platform"]: d for d in step["drafts"]}
    assert drafts["mastodon"]["posted"]["keep_from"]
    assert drafts["x"]["posted"]["keep_from"] is None
    assert "X" in drafts["x"]["posted"]["keep_problem"]

    keep = [rows["mastodon"]["id"], rows["x"]["id"]]
    result = review_steps.decide(idea_id, [], keep=keep)

    assert [row["old"] for row in result["kept"]] == [keep[0]]
    assert "does not allow" in result["skipped"][0]["reason"]
    kept = get_content(result["kept"][0]["new"])
    assert kept["body"] == get_content(source)["body"] and kept["approved_at"]
    assert get_content(keep[0])["rejected_at"]
    assert REUSE_REASON in _blocks(kept["id"])[0]

    undone = review_steps.undo([keep[0]], [kept["id"]])

    assert undone == {"returned": [keep[0]], "kept": []}
    assert not get_content(kept["id"])["approved_at"]
    (step,) = review_steps.steps()
    assert {d["id"] for d in step["drafts"]} == set(keep)
    with pytest.raises(ValueError):
        review_steps.decide(idea_id, [keep[0]], keep=[keep[0]])


async def test_undo_leaves_a_kept_text_that_is_posting(model):
    idea_id = idea(("mastodon",))
    posted(idea_id, "mastodon", 70)
    await write()
    old = waiting(idea_id)["mastodon"]["id"]
    new = review_steps.decide(idea_id, [], keep=[old])["kept"][0]["new"]
    assert claim_content_for_publish(new) is not None

    assert review_steps.undo([old], [new]) == {"returned": [], "kept": [old]}
    assert get_content(new)["approved_at"] and get_content(old)["rejected_at"]


def test_an_old_text_without_its_ad_label_or_link_is_not_kept():
    idea_id = idea(("mastodon",))
    row = get_idea(idea_id)
    post = {"body": f"{OLD}\n{LINK}", "at": "2026-01-01T00:00:00+00:00"}
    assert review_steps._keep_problem(row, "mastodon", post) is None
    referral = {**row, "type": "RefLink"}
    assert "#ad" in review_steps._keep_problem(referral, "mastodon", post)
    labelled = {**post, "body": f"{OLD} #ad\n{LINK}"}
    assert review_steps._keep_problem(referral, "mastodon", labelled) is None
    assert "carries #ad" in review_steps._keep_problem(row, "mastodon", labelled)
    gone = {**post, "body": OLD}
    assert "link" in review_steps._keep_problem(row, "mastodon", gone)


# --- the view and the routes -----------------------------------------------------
def test_changed_words_are_marked_and_nothing_is_lost():
    old, new = "I map my work\nover time. #Art", "I chart my work\nover the years. #Art"
    found = changed_words(old, new)
    assert "".join(text for text, _ in found["old"]) == old
    assert "".join(text for text, _ in found["new"]) == new
    assert [t.strip() for t, changed in found["new"] if changed] == [
        "chart",
        "the years.",
    ]


async def test_the_routes_keep_and_undo_and_only_the_operator_may(model):
    idea_id = idea(("mastodon",))
    posted(idea_id, "mastodon", REST_DAYS)
    await write()
    draft = waiting(idea_id)["mastodon"]["id"]
    client = TestClient(app)
    listed = client.get("/api/review/ideas").json()["ideas"][0]["drafts"][0]
    assert listed["refreshes"] and listed["posted"]["changes"]["old"]
    with pytest.raises(ActionError):
        actions.run(
            "review.decide", {"idea_id": idea_id, "keep": [draft]}, origin="agent"
        )

    body = {"idea_id": idea_id, "keep": [draft]}
    kept = client.post("/api/review/decide", json=body).json()["kept"]
    assert kept[0]["old"] == draft
    undone = client.post(
        "/api/review/undo", json={"content_ids": [draft], "kept": [kept[0]["new"]]}
    )
    assert undone.json()["returned"] == [draft]
