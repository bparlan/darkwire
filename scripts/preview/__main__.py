"""``just preview``: Darkwire with sample data and a pretend world.

* ``just preview``: go on where the preview was left.
* ``just preview fresh``: start again with new sample data.
* ``just preview FILE``: look at a copy of a Darkwire backup.

Nothing here can reach an account or the network (``fence.py``), and nothing it
does touches another copy's data.
"""

from __future__ import annotations

import os
import shutil
import socket
import sqlite3
import sys
from pathlib import Path

from scripts.preview import fence

ROOT = Path(__file__).resolve().parents[2]
#: The tests use a folder and a port of their own.
HOME = Path(os.environ.get("DARKWIRE_PREVIEW_HOME") or ROOT / "runtime" / "preview")
PORT = int(os.environ.get("DARKWIRE_PREVIEW_PORT") or 8010)
ADDRESS = f"http://127.0.0.1:{PORT}"
SAMPLE, COPY = "sample", "copy"
#: Marks a folder this program made; no other is ever emptied.
MARK = ".darkwire-preview"
#: Facts about the copy's own place and accounts, wrong here.
FORGET_SETTINGS = ("moved_out", "live_place")
FORGET_FLAGS = ("telegram_%", "api_checked:%", "api_handle:%", "api_refused%", "halt%")


def _settings(folder: Path) -> dict[str, str]:
    """What the preview runs with; every key is pretend."""
    return {
        "AUTONOMEDIA_DB_PATH": str(folder / "autonomedia.db"),
        "AUTONOMEDIA_LOG_FILE": str(folder / "log.jsonl"),
        "BROWSER_DATA_DIR": str(folder / "browser"),
        "PLAYWRIGHT_BROWSERS_PATH": str(folder / "no-browser"),
        "AUTONOMEDIA_HOME_ENV": str(folder / "no-env"),
        "AUTONOMEDIA_PORT": str(PORT),
        "AUTONOMEDIA_PLACE": "preview",
        "AUTONOMEDIA_LLM": "off",
        "PUBLISH_ENABLED": "true",
        "MASTODON_ACCESS_TOKEN": "pretend",
        "BLUESKY_HANDLE": "preview.example",
        "BLUESKY_APP_PASSWORD": "pretend",
        "THREADS_ACCESS_TOKEN": "pretend",
        "BUFFER_API_KEY": "pretend",
        "NEYNAR_API_KEY": "pretend",
        "NEYNAR_SIGNER_UUID": "pretend",
        "SITE_GITHUB_TOKEN": "site-token",
        "TELEGRAM_BOT_TOKEN": "4242:pretend-token_canary",
    }


def _alone() -> None:
    """Stop when a preview runs already: its data would be pulled away under it."""
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", PORT))
        except OSError:
            raise SystemExit(
                f"something already runs at {ADDRESS}. If it is the preview, use it, "
                "or end it with Ctrl-C first"
            ) from None


def _empty(folder: Path) -> None:
    if folder.exists():
        if not (folder / MARK).exists():
            raise SystemExit(f"{folder} was not made by the preview; look at it first")
        shutil.rmtree(folder)
    folder.mkdir(parents=True, mode=0o700)
    (folder / MARK).touch()


def _copy(source: Path, folder: Path) -> None:
    """A copy of a backup, without what belongs to its own place."""
    if not source.is_file():
        raise SystemExit(f"there is no file {source}")
    _empty(folder)
    with (
        sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True) as old,
        sqlite3.connect(folder / "autonomedia.db") as new,
    ):
        old.backup(new)
        for key in FORGET_SETTINGS:
            new.execute("DELETE FROM settings WHERE key = ?", (key,))
        for name in FORGET_FLAGS:
            new.execute("DELETE FROM runtime_flags WHERE name LIKE ?", (name,))
        new.execute("UPDATE jobs SET status = 'failed' WHERE status != 'done'")


def main(wish: str = "") -> None:
    """Prepare the data, shut the door, and serve."""
    _alone()
    folder = HOME / (COPY if wish not in ("", "fresh") else SAMPLE)
    if wish not in ("", "fresh"):
        _copy(Path(wish).expanduser(), folder)
    elif wish == "fresh" or not (folder / "autonomedia.db").exists():
        _empty(folder)
    fence.close(_settings(folder))

    # Only now: Darkwire reads its settings from the environment.
    from scripts.preview import serve

    serve.run(folder, ADDRESS)


if __name__ == "__main__":
    main(*sys.argv[1:2])
