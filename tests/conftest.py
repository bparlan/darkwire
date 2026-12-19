"""Shared test environment.

Tests pin the stored-draft contract, not a model's output, so the rewrite kill
switch is forced off unless a test overrides it.
"""

import logging
import os

import pytest

from autonomedia.core.database import close_connection


@pytest.fixture(autouse=True)
def _clean_operator_environment(monkeypatch):
    # Runs first: the shell that starts pytest may export the operator's own
    # settings (PUBLISH_PLATFORMS, SCHEDULER_MODE, ...). Every variable Darkwire
    # documents starts unset; fixtures and tests below set what they need.
    from autonomedia.core.config.settings import documented_names

    for name in documented_names():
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


@pytest.fixture(autouse=True)
def _template_drafts_only(_clean_operator_environment, monkeypatch):
    monkeypatch.setenv("AUTONOMEDIA_LLM", "off")


@pytest.fixture(autouse=True)
def _testclient_host(_clean_operator_environment, monkeypatch):
    # TestClient sends ``Host: testserver``; the request guard serves loopback
    # names only. test_request_guard.py clears this to test the real allowlist.
    monkeypatch.setenv("AUTONOMEDIA_ALLOWED_HOSTS", "testserver")
