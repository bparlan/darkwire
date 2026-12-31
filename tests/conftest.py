"""Shared test environment.

Tests pin the stored-draft contract, not a model's output, so the rewrite kill
switch is forced off unless a test overrides it.
"""

import logging
import os
from pathlib import Path

import httpx
import pytest

from autonomedia.core.database import close_connection


@pytest.fixture(autouse=True)
def _clean_operator_environment(monkeypatch):
    # Runs first: the shell that starts pytest may export the operator's own
    # settings (PUBLISH_PLATFORMS, SCHEDULER_MODE, ...). Every variable ownwire
    # documents starts unset; fixtures and tests below set what they need.
    from autonomedia.core.config.settings import documented_names

    # The gateway also reads the OpenAI pair, which .env.example does not list.
    # Left set, a test that needs a key passes here and fails in CI.
    for name in (*documented_names(), "OPENAI_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _isolated_database(_clean_operator_environment, tmp_path, monkeypatch):
    # Settings resolve through the database, so a test that never asked for a
    # DB would otherwise read (and could write) the operator's real one.
    # Test-level ``db`` fixtures run after this one and point elsewhere.
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "isolated.db"))
    monkeypatch.delenv("AUTONOMEDIA_SAFE_MODE", raising=False)
    yield
    close_connection()


API_SECRETS = (
    "MASTODON_ACCESS_TOKEN",
    "BLUESKY_HANDLE",
    "BLUESKY_APP_PASSWORD",
    "THREADS_ACCESS_TOKEN",
    "THREADS_APP_SECRET",
    "BUFFER_API_KEY",
    "BUFFER_CHANNELS",
    "NEYNAR_API_KEY",
    "NEYNAR_SIGNER_UUID",
    "NOSTR_SECRET_KEY",
    "NOSTR_RELAYS",
    "LENS_APP_ADDRESS",
    "SITE_GITHUB_TOKEN",
    "TELEGRAM_BOT_TOKEN",
)


@pytest.fixture(autouse=True)
def _restore_environment():
    # load_settings() writes .env values straight into os.environ, which
    # monkeypatch does not undo; put the environment back after every test so
    # the operator's settings never leak into the next one.
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture(autouse=True)
def _no_real_platform(_clean_operator_environment, monkeypatch):
    # A test that runs an entry point loads the operator's .env into the
    # process; its API credentials must never reach a later test. Tests that
    # need a credential set a fake one themselves.
    for name in API_SECRETS:
        monkeypatch.delenv(name, raising=False)
    # Never read the operator's home ~/.env into a test.
    monkeypatch.setenv("AUTONOMEDIA_HOME_ENV", "/nonexistent/darkwire-test.env")
    # And an API client may only talk to a mocked transport: a request that
    # would leave the machine fails the test instead.
    from autonomedia import apis

    real_client = apis.http_client

    def mocked_only(transport=None):
        if transport is None:
            raise RuntimeError("tests must not reach a real platform API")
        return real_client(transport)

    monkeypatch.setattr(apis, "http_client", mocked_only)
    # Nostr talks to relays over websockets: refused unless a test fakes them.
    from autonomedia.apis import nostr

    def no_relay(url):
        raise RuntimeError(f"tests must not reach a real Nostr relay ({url})")

    monkeypatch.setattr(nostr, "open_relay", no_relay)
    # Buffer reuses a channel lookup per process; each test starts without one.
    from autonomedia.apis import buffer

    monkeypatch.setattr(buffer, "_channel_cache", {})


@pytest.fixture(autouse=True)
def _isolated_browser_profiles(_clean_operator_environment, tmp_path, monkeypatch):
    # Never read the operator's signed-in profiles or their session.json
    # (audit v2.0 F1): every profile lives under this test's tmp dir, and no
    # per-platform override from the shell points back at the real ones.
    from autonomedia.core.config import PLATFORMS

    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "browser_profiles"))
    for platform in PLATFORMS:
        monkeypatch.delenv(f"{platform.upper()}_BROWSER_DATA_DIR", raising=False)


TESTS_DIR = Path(__file__).parent
# The fast suites may never touch the network or a real browser; simulation,
# integration and e2e start their own servers and browsers on purpose.
OFFLINE_SUITES = frozenset({"unit", "ai"})
# The transport httpx uses when a test passes none: the real network.
NETWORK_TRANSPORT = httpx.AsyncHTTPTransport


def _offline_suite(request) -> bool:
    try:
        relative = Path(request.node.path).relative_to(TESTS_DIR)
    except ValueError:
        return False
    return relative.parts[0] in OFFLINE_SUITES


@pytest.fixture(autouse=True)
def _no_network_or_browser(request, monkeypatch):
    # Audit v2.0 F2: every httpx.AsyncClient (research fetch, the AI client,
    # anything new) may only send through a transport the test supplied
    # (MockTransport, ASGITransport, a fake), and no test in the fast suites
    # may launch Chromium.
    if not _offline_suite(request):
        return
    real_send = httpx.AsyncClient.send

    async def in_process_only(self, request, *args, **kwargs):
        if isinstance(self._transport_for_url(request.url), NETWORK_TRANSPORT):
            raise RuntimeError(f"tests must not reach the network ({request.url})")
        return await real_send(self, request, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "send", in_process_only)

    from playwright.async_api import BrowserType as AsyncBrowserType
    from playwright.sync_api import BrowserType as SyncBrowserType

    def no_browser(*args, **kwargs):
        raise RuntimeError("tests must not launch a real browser")

    for browser_type in (AsyncBrowserType, SyncBrowserType):
        for name in ("launch", "launch_persistent_context", "connect_over_cdp"):
            monkeypatch.setattr(browser_type, name, no_browser)


@pytest.fixture(autouse=True)
def _isolated_log_file(_clean_operator_environment, tmp_path, monkeypatch):
    # An entry point under test (``web.main.main``) installs the runtime log
    # file; it must land in tmp, and its handler must not outlive the test.
    monkeypatch.setenv("AUTONOMEDIA_LOG_FILE", str(tmp_path / "autonomedia.jsonl"))
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    yield
    for handler in root.handlers:
        if handler not in saved_handlers:
            handler.close()
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)


@pytest.fixture(autouse=True)
def _first_posts_confirmed(request, monkeypatch):
    # The P2.4 gate blocks automatic publishing until an operator confirms a
    # supervised first post. Scheduler tests predate it and test other rules,
    # so every platform counts as confirmed unless a test opts into the gate
    # with ``@pytest.mark.first_post_gate``.
    if request.node.get_closest_marker("first_post_gate"):
        return
    from autonomedia.core import first_post
    from autonomedia.core.config import PLATFORMS

    monkeypatch.setattr(first_post, "confirmed_platforms", lambda: set(PLATFORMS))


@pytest.fixture(autouse=True)
def _any_time(_clean_operator_environment, monkeypatch):
    # Posting windows (P5.1) depend on the clock; tests that are not about them
    # must not pass or fail by the hour they run. Window tests set their own.
    monkeypatch.setenv("POSTING_WINDOWS", "any")
    # Irregular times (v0.60.0) too: only their own tests ask for them.
    monkeypatch.setenv("SCHED_SPREAD_MINUTES", "0")


@pytest.fixture(autouse=True)
def _template_drafts_only(_clean_operator_environment, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_LLM", "off")


@pytest.fixture(autouse=True)
def _testclient_host(_clean_operator_environment, monkeypatch):
    # TestClient sends ``Host: testserver``; the request guard serves loopback
    # names only. test_request_guard.py clears this to test the real allowlist.
    monkeypatch.setenv("AUTONOMEDIA_ALLOWED_HOSTS", "testserver")


# --- the event loop never waits on the database lock (audit v2.0 E1) -----------
_SRC_MARKER = f"{os.sep}autonomedia{os.sep}"
#: A command-line run owns its whole process, so blocking there stalls nothing.
_LOOP_LOCK_ALLOWED = (f"{_SRC_MARKER}cli{os.sep}",)


def _project_coroutine(frame) -> str | None:
    """The innermost project coroutine on the stack, or ``None``."""
    import inspect

    callee = None
    while frame is not None:
        name = frame.f_code.co_filename
        if f"{os.sep}tests{os.sep}" in name:
            return None  # a test double or the test itself made the call
        if _SRC_MARKER in name and frame.f_code.co_flags & inspect.CO_COROUTINE:
            if any(allowed in name for allowed in _LOOP_LOCK_ALLOWED):
                return None
            where = f"{name.split(_SRC_MARKER)[-1]}:{frame.f_lineno}"
            return f"{where} {frame.f_code.co_name} -> {callee}"
        callee = frame.f_code.co_name
        frame = frame.f_back
    return None


@pytest.fixture(autouse=True)
def _no_database_lock_on_the_event_loop(monkeypatch):
    """Fail a test in which project async code takes ``_db_lock`` on the loop.

    While a worker thread holds the lock (a backup's VACUUM, retention), such a
    call would stall the web app, scheduler and worker together. Sync work in
    async code goes through ``asyncio.to_thread`` or an ``async_*`` wrapper.
    A test's own async code may call the database directly.
    """
    import asyncio
    import sys

    from autonomedia.core.database import connection

    found: list[str] = []
    original = connection._TxLock.__enter__

    def checked_enter(self):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return original(self)
        if connection._conn is None:
            # The first open of the process: the app does it in a worker
            # thread at startup; a test may first touch the database here.
            return original(self)
        where = _project_coroutine(sys._getframe(1))
        if where is not None and where not in found:
            found.append(where)
        return original(self)

    monkeypatch.setattr(connection._TxLock, "__enter__", checked_enter)
    yield
    if found:
        pytest.fail(
            "the database lock was taken on the event loop by: " + ", ".join(found)
        )
