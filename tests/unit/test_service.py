"""Setting a copy up and stopping it: what must never happen."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import pytest

from autonomedia import service
from autonomedia.core import instance
from autonomedia.core.netutil import port_is_free


@pytest.fixture
def root(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "root"
    folder.mkdir()
    (folder / ".env.example").write_text("A=1\nAUTONOMEDIA_PORT=8000\nB=2\n")
    monkeypatch.setattr(service, "load_settings", lambda: None)
    return folder


def _listening(host: str = "127.0.0.1") -> socket.socket:
    other = socket.socket()
    other.bind((host, 0))
    other.listen()
    return other


def test_setup_keeps_an_env_file_and_a_database(root: Path, tmp_path: Path) -> None:
    (root / ".env").write_text("MINE=1\n")
    database = tmp_path / "isolated.db"
    database.write_bytes(b"not to be touched")
    answer = service.setup(root)
    assert answer["changed"] is False
    assert (root / ".env").read_text() == "MINE=1\n"
    assert database.read_bytes() == b"not to be touched"


def test_setup_takes_the_first_free_port(root: Path, monkeypatch) -> None:
    monkeypatch.setattr(service, "port_is_free", lambda port: port == 8003)
    service.setup(root)
    assert (root / ".env").read_text() == "A=1\nAUTONOMEDIA_PORT=8003\nB=2\n"
    monkeypatch.setattr(service, "port_is_free", lambda port: False)
    with pytest.raises(service.ServiceError):
        service.free_port()


def test_a_port_is_free_only_when_nobody_answers_there() -> None:
    # On macOS 127.0.0.1 can be bound beside a program that listens everywhere.
    for host in ("127.0.0.1", "0.0.0.0"):
        with _listening(host) as other:
            port = other.getsockname()[1]
            assert port_is_free(port) is False
    assert port_is_free(port) is True


def _kill_nothing(monkeypatch) -> list[tuple[int, int]]:
    sent: list[tuple[int, int]] = []
    real = os.kill

    def kill(pid: int, number: int) -> None:
        if number:
            sent.append((pid, number))
        else:
            real(pid, number)

    monkeypatch.setattr(os, "kill", kill)
    return sent


def test_stop_never_signals_a_program_that_only_has_the_number(monkeypatch) -> None:
    # The app died; the kernel gave its number to another program (here: us).
    instance.lock_path().write_text(
        json.dumps({"pid": os.getpid(), "role": "app", "launched_by": "command"})
    )
    sent = _kill_nothing(monkeypatch)
    assert instance.holder() is None
    assert service.stop() == {"changed": False, "running": False}
    assert sent == []


def test_stop_leaves_an_app_started_by_hand(monkeypatch) -> None:
    sent = _kill_nothing(monkeypatch)
    with _listening() as other:  # given back: nobody answers there, 8000 may
        monkeypatch.setenv("AUTONOMEDIA_PORT", str(other.getsockname()[1]))
    with instance.instance_lock(role="app", url="http://127.0.0.1:1/"):
        assert instance.holder()["pid"] == os.getpid()
        with pytest.raises(service.ServiceError) as refused:
            service.stop()
        assert refused.value.code == "refused"
        found = service.status()
    assert sent == []
    assert (found["running"], found["healthy"]) == (True, False)
    assert found["started_by"] == "hand"
