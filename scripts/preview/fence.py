"""Keep a process to itself: no network, no other program, none of your settings.

Everything the preview talks to is pretend and lives in memory. This is the
second lock: should a part of Darkwire be forgotten there, its connection is
refused by Python itself. An audit hook cannot be taken away again.
"""

from __future__ import annotations

import os
import sys
from typing import Any

#: What a program needs from the shell; every setting and secret stays outside.
KEEP = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TERM", "TMPDIR", "VIRTUAL_ENV", "TZ")
_OWN = {None, "", "localhost", "127.0.0.1", "::1", b"localhost", b"127.0.0.1"}

#: The one program Darkwire starts by itself: it works out the next days on a copy of
#: the data, sends nothing, and inherits the pretend settings.
FORECAST = [sys.executable, "-m", "autonomedia.forecast"]


class Fenced(ConnectionRefusedError):
    """Something tried to leave the preview."""


def _guard(event: str, args: tuple[Any, ...]) -> None:
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        address = args[1] if len(args) > 1 else None
        if isinstance(address, tuple):  # a path is a socket on this machine
            raise Fenced("the preview does not use the network")
    elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
        if args[0] not in _OWN:
            raise Fenced("the preview does not look up addresses")
    elif event == "subprocess.Popen" and list(args[1][:3]) == FORECAST:
        return
    elif event in ("subprocess.Popen", "os.posix_spawn", "os.exec", "os.system"):
        raise Fenced("the preview starts no other program")


def close(settings: dict[str, str]) -> None:
    """Forget the shell's settings, take these, and shut the door for good."""
    kept = {name: os.environ[name] for name in KEEP if name in os.environ}
    os.environ.clear()
    os.environ.update(kept | settings)
    sys.addaudithook(_guard)


__all__ = ["Fenced", "close"]
