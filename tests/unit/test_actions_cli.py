"""M26: ``actions`` and ``do``, the agent surface of the CLI (spec M26S1)."""

from __future__ import annotations

import json

import pytest

from autonomedia.cli import main as cli
from autonomedia.core.config import settings
from autonomedia.core.database import close_connection, save_content, store_idea


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "cli.db"))
    # main() loads .env; the operator's file must not leak into the suite.
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    try:
        yield
    finally:
        close_connection()


def _do(capsys, *argv: str) -> tuple[int, dict]:
    code = 0
    try:
        cli.main(["do", *argv])
    except SystemExit as stop:
        code = int(stop.code or 0)
    out = capsys.readouterr().out
    return code, json.loads(out)


def test_actions_json_lists_the_registry_and_the_origins(db, capsys):
    from autonomedia import actions

    cli.main(["actions", "--json"])
    listed = json.loads(capsys.readouterr().out)

    assert [a["name"] for a in listed["actions"]] == sorted(actions.ACTIONS)
    assert listed["origins"]["agent"] == ["articles", "draft", "read", "suggest"]


def test_do_answers_one_json_envelope(db, capsys):
    code, answer = _do(
        capsys,
        "ideas.create",
        "--agent",
        "-p",
        "topic=Launch",
        "-p",
        "content=We launch today.",
        "-p",
        'platforms=["mastodon"]',
    )
    assert code == 0
    assert answer["ok"] is True and answer["action"] == "ideas.create"

    code, listed = _do(capsys, "ideas.list", "--agent", "--input", '{"limit": 5}')
    assert code == 0 and listed["result"]["count"] == 1


@pytest.mark.parametrize(
    ("argv", "code", "error"),
    [
        (["no.such"], 2, "invalid"),
        (["ideas.list", "-p", "nokey"], 2, "invalid"),
        (["ideas.list", "--input", "{not json"], 2, "invalid"),
        (["ideas.list", "--input", "[1, 2]"], 2, "invalid"),
        (["ideas.get", "-p", "idea_id=missing"], 3, "not_found"),
    ],
)
def test_errors_map_to_exit_codes(db, capsys, argv, code, error):
    got, answer = _do(capsys, *argv, "--agent")
    assert got == code
    assert answer["ok"] is False and answer["error"]["code"] == error


def test_the_agent_origin_from_the_environment_is_refused_approval(
    db, capsys, monkeypatch
):
    idea_id = store_idea("t", "c", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft.")["id"]
    monkeypatch.setenv("AUTONOMEDIA_AGENT", "1")

    code, answer = _do(capsys, "drafts.approve", "-p", f"content_id={content_id}")

    assert code == 4 and answer["error"]["code"] == "refused"


def test_without_agent_the_operator_may_approve(db, capsys, monkeypatch):
    monkeypatch.delenv("AUTONOMEDIA_AGENT", raising=False)
    idea_id = store_idea("t", "c", ["mastodon"])
    content_id = save_content(idea_id, "mastodon", "Draft.")["id"]

    code, answer = _do(capsys, "drafts.approve", "-p", f"content_id={content_id}")

    assert code == 0 and answer["result"]["draft"]["approved_at"]


def test_an_unexpected_error_is_still_one_json_answer(db, capsys, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr("autonomedia.actions.run", broken)

    code, answer = _do(capsys, "ideas.list", "--agent")

    assert code == 1
    assert answer["error"]["code"] == "error"
    assert "disk on fire" in answer["error"]["message"]
