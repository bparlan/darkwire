"""M41S2: one question a day, whose answer is a private note.

* The rules are pure: which question fits, and when one is due.
* At most one question is open; answering stores a note in the same step.
* Agents, MCP and Chat cannot reach a question; no event or log holds its words.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from autonomedia import actions, worker
from autonomedia.actions import ActionError, Permission
from autonomedia.ai import freellmapi
from autonomedia.apis import InboxItem
from autonomedia.content.language import language_of
from autonomedia.core import jobs
from autonomedia.core.config import registry
from autonomedia.core.database import (
    add_note,
    drop_note,
    get_pool,
    get_question,
    join_campaign,
    open_question,
    pause_idea,
    store_idea,
)
from autonomedia.engagement import store
from autonomedia.mcp_server import server
from autonomedia.questions import job, templates, triggers
from autonomedia.web.app import app

ZONE = ZoneInfo("Europe/Istanbul")
EVENING = datetime(2027, 3, 10, 18, 0, tzinfo=ZONE)
DAY = timedelta(days=1)
#: Long enough to get no follow-up.
LONG = "Beginners worry about tools " * 7


@pytest.fixture(autouse=True)
def _istanbul():
    registry.save({"timezone": "Europe/Istanbul"})


@pytest.fixture
def client():
    with TestClient(app) as made:
        yield made


def _sql(statement: str, params: tuple = ()) -> None:
    get_pool().execute(statement, params)
    get_pool().commit()


def _date_note(note_id: str, at: datetime) -> None:
    _sql(
        "UPDATE notes SET created_at = ? WHERE id = ?",
        (at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"), note_id),
    )


def _campaign(*ages: int, name: str = "Vesting") -> tuple[str, list[str]]:
    ids = [store_idea(name, f"text {n}", ["mastodon"]) for n in range(len(ages))]
    for idea, age in zip(ids, ages, strict=True):
        _sql(
            "UPDATE ideas SET created_at = ? WHERE id = ?",
            ((EVENING - age * DAY).astimezone(UTC).isoformat(), idea),
        )
    return join_campaign(ids, name)["id"], ids


def _asked(now: datetime = EVENING) -> dict:
    row = job.ask(now)
    assert row is not None
    return row


# --- which question ------------------------------------------------------------------
def test_a_note_comes_before_a_campaign_and_a_campaign_before_an_opinion():
    assert _asked()["kind"] == "opinion"
    _sql("DELETE FROM questions")
    _campaign(60, 40)
    assert _asked()["text"] == "What changed in Vesting since you last wrote about it?"
    _sql("DELETE FROM questions")
    note = add_note("Why the client paid late")["id"]
    _date_note(note, EVENING - 2 * DAY)
    row = _asked()
    assert (row["kind"], row["subject_id"]) == ("note", note)
    assert row["text"] == "You wrote this on 8 March. What made you think it?"


@pytest.mark.parametrize(
    ("age", "fits"),
    [(timedelta(hours=23), False), (DAY, True), (7 * DAY, False)],
)
def test_a_note_is_asked_about_between_one_and_seven_days(age, fits):
    note = {"id": "n", "text": "x", "question_id": None}
    note["created_at"] = (EVENING - age).astimezone(UTC).isoformat()
    found = triggers.pick(triggers.Facts(now=EVENING, language="en", notes=[note]))
    assert (found is not None) is fits


def test_an_answer_is_not_asked_about_again():
    row = _asked()
    answer = job.current(EVENING)
    assert answer and answer["id"] == row["id"]
    note = actions.run(
        "questions.answer", {"question_id": row["id"], "text": LONG}, origin="operator"
    )["note"]
    _date_note(note["id"], EVENING)
    assert _asked(EVENING + 2 * DAY)["kind"] == "opinion"


def test_a_campaign_fits_only_when_quiet_and_not_paused():
    _, ids = _campaign(60, 29)
    assert _asked()["kind"] == "opinion"
    _sql("DELETE FROM questions")
    _sql("UPDATE ideas SET created_at = '2027-01-01 00:00:00'")
    assert job.candidate(EVENING).kind == "gap"
    for idea in ids:
        pause_idea(idea)
    assert job.candidate(EVENING).kind == "opinion"


def test_a_subject_rests_for_thirty_days():
    campaign, _ = _campaign(60, 40)
    first = _asked()
    assert first["subject_id"] == campaign
    actions.run("questions.skip", {"question_id": first["id"]}, origin="operator")
    assert job.candidate(EVENING + 29 * DAY).kind == "opinion"
    assert job.candidate(EVENING + 30 * DAY).kind == "gap"


def test_opinions_take_turns_and_the_operators_list_replaces_ours():
    ours = templates.OPINIONS["en"]
    asked = {triggers.subject_of_opinion(ours[0]): EVENING - DAY}
    facts = triggers.Facts(now=EVENING, language="en", opinions=ours, asked=asked)
    assert triggers.pick(facts).text == ours[1]

    registry.save({"question_opinions": "One, with a comma?\nTwo?\n\n two? "})
    assert registry.get("question_opinions") == ("One, with a comma?", "Two?")
    assert _asked()["text"] == "One, with a comma?"

    all_asked = {triggers.subject_of_opinion(text): EVENING - DAY for text in ours}
    facts = triggers.Facts(now=EVENING, language="en", opinions=ours, asked=all_asked)
    assert triggers.pick(facts) is None


# --- the words -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Müşteri neden geç ödedi, anlamadım", "tr"),
        ("bir fikir var ama ne", "tr"),
        ("Why the client paid late", "en"),
        ("Berlin", "fallback"),
        ("The office in Zürich", "en"),
        ("I met Ayşe in İstanbul and we talked about the game", "en"),
        ("İstanbul", "tr"),
        ("https://example.com", "fallback"),
    ],
)
def test_the_language_of_a_note_is_told_in_code(text, language):
    assert language_of(text, "fallback") == language


def test_both_languages_have_the_same_questions():
    assert len(templates.OPINIONS["en"]) == len(templates.OPINIONS["tr"]) == 20
    for language, texts in templates.OPINIONS.items():
        assert len(set(texts)) == len(texts)
        assert {language_of(text, language) for text in texts} == {language}
    assert templates.about_note(date(2027, 2, 3), "tr").startswith("Bunu 3 Şubat")
    registry.save({"question_language": "tr"})
    assert _asked()["text"] == templates.OPINIONS["tr"][0]


# --- when ----------------------------------------------------------------------------
def test_one_a_day_from_the_set_hour_in_local_time():
    assert job.ask(EVENING.replace(hour=16, minute=59)) is None
    row = _asked(EVENING.replace(hour=17))
    assert job.ask(EVENING) is None  # one is open
    actions.run("questions.skip", {"question_id": row["id"]}, origin="operator")
    assert job.ask(EVENING.replace(hour=23, minute=59)) is None
    assert job.ask(EVENING.replace(hour=1) + DAY) is None
    assert job.ask(EVENING.replace(hour=17) + DAY)


def test_three_skips_make_it_weekly_until_an_answer():
    now = EVENING
    for _ in range(3):
        row = _asked(now)
        _sql(
            "UPDATE questions SET status = 'skipped', closed_at = ? WHERE id = ?",
            (row["asked_at"], row["id"]),
        )
        now += DAY
    last = now - DAY
    assert job.ask(last + 6 * DAY) is None
    row = _asked(last + 7 * DAY)
    actions.run(
        "questions.answer", {"question_id": row["id"], "text": LONG}, origin="operator"
    )
    _sql(
        "UPDATE questions SET closed_at = ? WHERE id = ?",
        ("2027-03-19 16:00:00", row["id"]),
    )
    assert job.ask(last + 8 * DAY)


def test_an_expired_question_is_no_skip():
    rows = [
        {"status": status, "closed_at": f"2027-03-0{n}", "parent_id": None}
        for n, status in enumerate(("answered", "skipped", "expired", "skipped"), 1)
    ]
    assert not triggers.slowed(rows)
    rows.append({"status": "skipped", "closed_at": "2027-03-05", "parent_id": None})
    assert triggers.slowed(rows)


def test_later_brings_it_back_at_the_next_hour_and_uses_that_day():
    row = _asked()
    job.later(row["id"], EVENING)
    back = EVENING.replace(hour=17) + DAY
    assert job.current(back - timedelta(seconds=1)) is None
    assert job.current(back)["id"] == row["id"]
    actions.run("questions.skip", {"question_id": row["id"]}, origin="operator")
    assert job.ask(back + timedelta(hours=1)) is None
    assert job.ask(back + DAY)


def test_an_open_question_expires_after_three_days_and_can_still_be_answered(client):
    row = _asked()
    end = EVENING + job.OPEN_FOR
    assert job.current(end - timedelta(seconds=1))
    assert job.current(end) is None
    job.plan(end)
    assert get_question(row["id"])["status"] == "expired"
    url = f"/api/questions/{row['id']}"
    assert client.post(f"{url}/skip").status_code == 409
    assert client.post(f"{url}/answer", json={"text": "Late"}).status_code == 201


def test_a_question_that_no_longer_fits_goes_away():
    note = add_note("Why the client paid late")["id"]
    _date_note(note, EVENING - 2 * DAY)
    row = _asked()
    assert job.current(EVENING)["note"]["text"] == "Why the client paid late"
    drop_note(note)
    assert job.current(EVENING) is None
    job.plan(EVENING)
    assert get_question(row["id"])["status"] == "expired"

    campaign, _ = _campaign(60, 40)
    tomorrow = EVENING + DAY
    row = _asked(tomorrow)
    assert job.current(tomorrow)["campaign"] == {"id": campaign, "name": "Vesting"}
    new = store_idea("Vesting", "a new angle", ["mastodon"])
    _sql("UPDATE ideas SET created_at = '2027-03-11 16:00:00' WHERE id = ?", (new,))
    join_campaign([_campaign_member(campaign), new])
    assert job.current(tomorrow) is None


def _campaign_member(campaign: str) -> str:
    return str(
        get_pool()
        .execute("SELECT id FROM ideas WHERE campaign_id = ?", (campaign,))
        .fetchone()[0]
    )


def test_switched_off_nothing_is_asked_or_shown():
    _asked()
    registry.save({"questions_enabled": False})
    assert job.current(EVENING) is None
    assert job.plan(EVENING + 5 * DAY) == {"queued": 0}
    assert open_question()["status"] == "open"


# --- the job -------------------------------------------------------------------------
def test_the_worker_asks_once(monkeypatch):
    registry.save({"question_hour": 0})
    monkeypatch.setattr(worker, "KINDS", {job.JOB_KIND: worker.KINDS[job.JOB_KIND]})
    assert asyncio.run(worker.run_cycle()) == 1
    assert open_question()
    assert asyncio.run(worker.run_cycle()) == 0


def test_a_day_that_failed_is_not_tried_again_every_minute(monkeypatch):
    now = datetime.now(UTC)
    registry.save({"question_hour": 0})
    monkeypatch.setattr(
        jobs, "failed_since", lambda *_: {now.astimezone(ZONE).date().isoformat()}
    )
    assert job.plan(now) == {"queued": 0}


# --- answer, skip, undo --------------------------------------------------------------
def test_an_answer_is_a_note_and_undo_takes_it_back(client):
    row = _asked()
    url = f"/api/questions/{row['id']}"
    assert client.post(f"{url}/answer", json={"text": " "}).status_code == 422
    assert get_question(row["id"])["status"] == "open"
    typed = f"  {LONG} \n"
    answered = client.post(f"{url}/answer", json={"text": typed}).json()
    assert answered["follow_up"] is None
    note = answered["note"]
    assert (note["text"], note["question"]) == (typed, row["text"])
    assert client.post(f"{url}/answer", json={"text": "Again"}).status_code == 409

    assert client.post(f"{url}/reopen").json()["status"] == "open"
    assert client.get(f"/api/notes/{note['id']}").json()["state"] == "dropped"

    second = client.post(f"{url}/answer", json={"text": LONG}).json()["note"]
    idea = {"topic": "T", "content": "C", "platforms": ["mastodon"]}
    made = client.post("/api/ideas", json=idea | {"source_note_id": second["id"]})
    assert made.status_code == 201
    assert client.post(f"{url}/reopen").status_code == 409  # already an idea


def test_a_skip_and_a_later_can_be_taken_back(client):
    row = _asked()
    url = f"/api/questions/{row['id']}"
    assert client.post(f"{url}/later").json()["later_until"]
    assert client.post(f"{url}/reopen").json()["later_until"] is None
    assert client.post(f"{url}/skip").json()["status"] == "skipped"
    assert client.post(f"{url}/later").status_code == 409
    newer = _asked(EVENING + DAY)
    assert client.post(f"{url}/reopen").status_code == 409  # another one is open
    client.post(f"/api/questions/{newer['id']}/skip")
    assert client.post(f"{url}/reopen").json()["status"] == "open"
    assert client.post("/api/questions/no/skip").status_code == 404


def test_an_answer_about_a_campaign_offers_that_campaign(client):
    _, ids = _campaign(60, 40)
    row = _asked()
    note = client.post(
        f"/api/questions/{row['id']}/answer", json={"text": "Rules changed"}
    ).json()["note"]
    asked = {"text": "Rules changed"}
    assert client.post("/api/ideas/read", json=asked).json()["campaign"] is None
    read = client.post("/api/ideas/read", json=asked | {"note_id": note["id"]}).json()
    assert sorted(read["campaign"]["idea_ids"]) == sorted(ids)
    assert read["topic"] == "Rules changed"  # joining is the operator's choice


# --- one more question (M41S3) -------------------------------------------------------
def _answer(row: dict, text: str, now: datetime = EVENING) -> dict:
    return job.answer(row["id"], text, now=now)


def test_a_short_answer_gets_one_more_question_and_no_chain(client):
    first = _answer(_asked(), "They fear the tools")
    more = first["follow_up"]
    assert (more["trigger"], more["text"]) == ("follow_up", "Can you give an example?")
    assert more["note"] == {"id": first["note"]["id"], "text": "They fear the tools"}

    done = _answer(more, "Last week one asked me about it")
    assert done["follow_up"] is None
    assert done["note"]["id"] == first["note"]["id"]
    assert done["note"]["text"] == (
        "They fear the tools\n\nLast week one asked me about it"
    )
    assert done["note"]["edited_at"] is None
    assert open_question() is None


@pytest.mark.parametrize(
    ("answer", "asked"),
    [
        ("Araçlardan korkuyorlar", "Bir örnek verebilir misin?"),
        ("Mesela geçen hafta biri sordu", "Bunu bilen biri neyi farklı yapmalı?"),
        ("The last 3 were like that", templates._SO_WHAT["en"]),
    ],
)
def test_the_follow_up_fits_the_answer(answer, asked):
    assert _answer(_asked(), answer)["follow_up"]["text"] == asked


def test_undo_takes_the_addition_off_and_undoing_the_answer_ends_it_all(client):
    row = _asked()
    first = _answer(row, "They fear it")
    note, more = first["note"]["id"], first["follow_up"]
    _answer(more, "An example")
    url = f"/api/questions/{more['id']}/reopen"
    assert client.post(url).json()["status"] == "open"
    assert client.get(f"/api/notes/{note}").json()["text"] == "They fear it"

    _answer(more, "Another")
    client.patch(f"/api/notes/{note}", json={"text": "Rewritten"})
    assert client.post(url).status_code == 409  # never cut into newer words
    assert client.get(f"/api/notes/{note}").json()["text"] == "Rewritten"

    reopened = client.post(f"/api/questions/{row['id']}/reopen")
    assert reopened.json()["status"] == "open"
    assert client.get(f"/api/notes/{note}").json()["state"] == "dropped"
    assert client.post(url).status_code == 404  # it went with the answer


def test_a_follow_up_makes_room_for_the_next_day_and_is_no_skip():
    row = _asked()
    more = _answer(row, "They fear it")["follow_up"]
    tomorrow = EVENING.replace(hour=17) + DAY
    assert job.current(tomorrow - timedelta(minutes=1))["id"] == more["id"]
    assert job.current(tomorrow) is None
    assert job.plan(tomorrow) == {"queued": 1}
    assert get_question(more["id"])["status"] == "expired"
    assert job.ask(tomorrow)

    skipped = {"status": "skipped", "closed_at": "2027-03-05", "parent_id": "x"}
    assert not triggers.slowed([skipped] * 3)


def test_a_used_note_takes_no_more_words(client):
    first = _answer(_asked(), "They fear it")
    idea = {"topic": "T", "content": "C", "platforms": ["mastodon"]}
    client.post("/api/ideas", json=idea | {"source_note_id": first["note"]["id"]})
    assert job.current(EVENING) is None
    url = f"/api/questions/{first['follow_up']['id']}/answer"
    assert client.post(url, json={"text": "More"}).status_code == 409


# --- questions from reactions (M41S3) ------------------------------------------------
def _post(topic: str, reactions: int | None, days: int = 2, **more) -> tuple[int, str]:
    idea = store_idea(topic, f"{topic} body", ["mastodon"])
    at = (more.get("now", EVENING) - days * DAY).astimezone(UTC).isoformat()
    cursor = get_pool().execute(
        "INSERT INTO post_history (idea_id, platform, status, last_posted_at, "
        "observed_text) VALUES (?, 'mastodon', 'published', ?, ?)",
        (idea, at, f"{topic} went out as this post"),
    )
    get_pool().commit()
    key = int(cursor.lastrowid or 0)
    if reactions is not None:
        store.save_metrics(key, "mastodon", {"likes": reactions})
    return key, idea


def _reply(key: int, text: str, author: str = "@ana", now: datetime | None = None):
    at = (now or datetime.now(UTC)).isoformat()
    item = InboxItem(
        external_id="r" + text[:9],
        kind="reply",
        author=author,
        author_name="Ana",
        text=text,
        url="",
        parent_id="p1",
        published_at=at,
    )
    store.save_inbox("mastodon", [item], {"p1": key})


WORDS = "I tried this with my own team and it worked, but only after we "
THOUGHT = WORDS + "agreed on who decides, which nobody tells you before you start."


@pytest.mark.parametrize(
    ("usual", "best", "fits"),
    [
        ([1, 1, 1, 1, 1], 5, True),
        ([1, 1, 1, 1, 1], 4, False),  # too few to mean anything
        ([2, 2, 2, 2, 9], 6, True),  # one earlier success does not raise the bar
        ([3, 3, 3, 3, 3], 8, False),
        ([1, 1, 1, 1], 9, False),  # not enough to compare with
        ([1, 1, 1, 1, None], 9, False),  # an unread post is not a quiet one
    ],
)
def test_a_post_that_did_far_better_than_usual_is_asked_about(usual, best, fits):
    for n, count in enumerate(usual):
        _post(f"Usual {n}", count, days=20)
    key, _ = _post("Loud", best)
    found = job.candidate(EVENING)
    assert (found.kind == "reaction") is fits
    if fits:
        assert found.subject == ("post", str(key))
        assert "Mastodon" in found.text


def test_an_old_success_is_not_asked_about():
    for n in range(5):
        _post(f"Usual {n}", 0, days=20)
    _post("Loud", 50, days=8)
    assert job.candidate(EVENING).kind == "opinion"


def test_a_thoughtful_reply_is_asked_about_first_and_shown(client):
    key, idea = _post("Teams", None)
    _reply(key, "Nice @ana https://a.example/" + "x" * 300)
    assert job.candidate(EVENING).kind == "opinion"
    _reply(key, THOUGHT)
    row = _asked()
    assert (row["kind"], row["subject_id"]) == ("reply", str(key))
    shown = job.current(EVENING)
    assert shown["post"]["text"] == "Teams went out as this post"
    assert (shown["reply"]["author_name"], shown["reply"]["text"]) == ("Ana", THOUGHT)

    note = job.answer(row["id"], LONG, now=EVENING)["note"]
    read = client.post("/api/ideas/read", json={"text": LONG, "note_id": note["id"]})
    assert read.json()["campaign"]["idea_ids"] == [idea]
    assert job.candidate(EVENING + 2 * DAY).kind == "opinion"  # the post rests


def test_a_hidden_sender_asks_nothing():
    key, _ = _post("Teams", None)
    _reply(key, THOUGHT)
    _asked()
    store.hide_sender("mastodon", "@ana")
    assert job.current(EVENING) is None
    get_pool().execute("DELETE FROM questions")
    get_pool().commit()
    assert job.candidate(EVENING).kind == "opinion"


# --- private -------------------------------------------------------------------------
def test_only_the_operator_may_run_a_question_action():
    row = _asked()
    names = {name for name in actions.ACTIONS if name.startswith("questions.")}
    assert names == {
        f"questions.{act}" for act in ("current", "answer", "skip", "later", "reopen")
    }
    for name in names:
        assert actions.ACTIONS[name].cls is Permission.PRIVATE
        for origin in actions.ORIGINS.keys() - {"operator"}:
            with pytest.raises(ActionError) as refused:
                actions.run(name, {"question_id": row["id"]}, origin=origin)
            assert refused.value.code == "refused"
    assert not [tool.name for tool in server.tools() if "question" in tool.name]


def test_the_operators_actions_report_what_is_wrong():
    row = _asked()
    actions.run("questions.skip", {"question_id": row["id"]}, origin="operator")
    for name, params, code in (
        ("questions.answer", {"question_id": row["id"], "text": "x"}, "conflict"),
        ("questions.later", {"question_id": "no"}, "not_found"),
    ):
        with pytest.raises(ActionError) as caught:
            actions.run(name, params, origin="operator")
        assert caught.value.code == code
    done = actions.run(
        "questions.reopen", {"question_id": row["id"]}, origin="operator"
    )
    assert done["question"]["status"] == "open"


def test_no_event_log_or_model_sees_the_words(client, monkeypatch, caplog):
    called: list[object] = []
    monkeypatch.setenv("AUTONOMEDIA_LLM", "on")
    monkeypatch.setenv("FREELLMAPI_API_KEY", "test-key")
    monkeypatch.setattr(freellmapi, "_client", lambda: called.append(1))
    caplog.set_level(logging.DEBUG)
    registry.save({"question_opinions": ["zebra-question?"]})
    caplog.clear()

    row = _asked()
    url = f"/api/questions/{row['id']}"
    client.post(f"{url}/later")
    client.post(f"{url}/skip")
    client.post(f"{url}/reopen")
    client.post(f"{url}/answer", json={"text": "zebra-answer"})

    assert called == []
    # The operator's own list is a setting; its change is recorded like any other.
    rows = [
        dict(r)
        for r in get_pool().execute(
            "SELECT * FROM events WHERE kind != 'settings.changed'"
        )
    ]
    kinds = [r["kind"] for r in rows if r["kind"].startswith("question.")]
    assert kinds == [
        f"question.{act}"
        for act in ("asked", "postponed", "skipped", "reopened", "answered", "asked")
    ]
    assert "zebra" not in json.dumps(rows)
    assert "zebra" not in json.dumps([str(r.__dict__) for r in caplog.records])
