"""``just preview``: everything to try, nothing that can get out."""

from __future__ import annotations

import os
import socket
import sqlite3
import subprocess
import sys

import pytest

from autonomedia.core.config import PROJECT_ROOT
from autonomedia.core.config.settings import documented_names
from autonomedia.core.database import close_connection, init_db, set_runtime_flag
from autonomedia.core.database.settings_store import write_settings
from scripts.preview import __main__ as preview

ESCAPES = {
    "an address": "socket.socket().connect(('93.184.216.34', 443))",
    "the real Darkwire on this computer": (
        "socket.socket().connect(('127.0.0.1', 8000))"
    ),
    "a name": "socket.getaddrinfo('api.telegram.org', 443)",
    "a message without a connection": (
        "socket.socket(type=socket.SOCK_DGRAM).sendto(b'x', ('9.9.9.9', 53))"
    ),
    "another program": "subprocess.run(['curl', 'https://example.com'])",
    "another program through asyncio": (
        "asyncio.run(asyncio.create_subprocess_exec('curl', 'https://example.com'))"
    ),
    "a request": "httpx.get('https://example.com')",
}


@pytest.mark.parametrize("escape", ESCAPES.values(), ids=ESCAPES.keys())
def test_the_fence_holds(escape):
    code = (
        "import asyncio, os, socket, subprocess, httpx\n"
        "from scripts.preview import fence\n"
        "fence.close({'A': 'b'})\n"
        "try:\n"
        f"    {escape}\n"
        "except (fence.Fenced, httpx.ConnectError) as exc:\n"
        "    print('held:', exc)\n"
    )
    ran = subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert ran.stdout.startswith("held: the preview"), ran.stderr[-500:]


def test_no_setting_or_secret_of_the_shell_comes_along():
    code = (
        "import os\n"
        "from scripts.preview import fence\n"
        "fence.close({'PUBLISH_ENABLED': 'true'})\n"
        "print(sorted(os.environ))\n"
    )
    names = documented_names() | {"OPENAI_API_KEY", "SOME_TOKEN"}
    ran = subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env={**os.environ, **dict.fromkeys(names, "real")},
        capture_output=True,
        text=True,
        timeout=30,
    )
    left = set(eval(ran.stdout))  # noqa: S307 - our own print
    assert left & names == {"PUBLISH_ENABLED"}


def test_every_key_in_the_preview_is_pretend(tmp_path):
    secrets = ("KEY", "TOKEN", "PASSWORD", "SECRET", "UUID")
    for name, value in preview._settings(tmp_path).items():
        if any(word in name for word in secrets):
            assert "pretend" in value or value == "site-token", name


def test_a_copy_leaves_the_backup_alone_and_forgets_its_place(tmp_path):
    init_db()
    write_settings({"moved_out": '"x"', "live_place": '"server"', "timezone": '"UTC"'})
    set_runtime_flag("telegram_owner", '{"id": 1}')
    set_runtime_flag("api_checked:x", "now")
    close_connection()
    source = tmp_path / "isolated.db"
    before = source.read_bytes()

    folder = tmp_path / "preview" / "copy"
    preview._copy(source, folder)

    assert source.read_bytes() == before
    with sqlite3.connect(folder / "autonomedia.db") as conn:
        assert conn.execute("SELECT key FROM settings").fetchall() == [("timezone",)]
        assert conn.execute("SELECT COUNT(*) FROM runtime_flags").fetchone()[0] == 0


def test_only_its_own_folder_is_ever_emptied(tmp_path):
    (tmp_path / "keep.txt").write_text("mine")
    with pytest.raises(SystemExit, match="not made by the preview"):
        preview._empty(tmp_path)
    assert (tmp_path / "keep.txt").exists()
    preview._empty(tmp_path / "new")
    (tmp_path / "new" / "old.txt").write_text("x")
    preview._empty(tmp_path / "new")
    assert not (tmp_path / "new" / "old.txt").exists()


def test_a_second_preview_does_not_pull_the_data_away(monkeypatch, tmp_path):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        monkeypatch.setattr(preview, "PORT", busy.getsockname()[1])
        monkeypatch.setattr(preview, "HOME", tmp_path)
        with pytest.raises(SystemExit, match="already runs"):
            preview.main("fresh")
    assert not list(tmp_path.glob("*/autonomedia.db"))
