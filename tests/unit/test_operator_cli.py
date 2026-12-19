"""Operator surface contract tests (INC-14).

Covers the settings-backed configuration API, the CLI login flow, the
packaging entry points, and the operator-facing justfile/.env.example
contracts. Every test is hermetic: no browser, no network, no real database
and no reliance on the developer's shell environment or ``.env``.
"""

import importlib
import re
import shutil
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from autonomedia.core.config import CONNECTABLE_PLATFORMS, PLATFORMS
from autonomedia.core.status import GREEN, UNINITIALIZED

ROOT = Path(__file__).resolve().parents[2]

settings_module = importlib.import_module("autonomedia.core.config.settings")
cli_main = importlib.import_module("autonomedia.cli.main")
cli_platforms = importlib.import_module("autonomedia.cli.commands.platforms")

# Every environment variable the settings contract is allowed to read. The
# fixture below removes them so a developer's .env/shell cannot leak in.
_SETTINGS_ENV_VARS = (
    "AUTONOMEDIA_DB_PATH",
    "BROWSER_DATA_DIR",
    "MASTODON_BROWSER_DATA_DIR",
    "LINKEDIN_BROWSER_DATA_DIR",
    "X_BROWSER_DATA_DIR",
    "MASTODON_URL",
    "LINKEDIN_URL",
    "X_URL",
)

_PLATFORMS = (
    "mastodon",
    "linkedin",
    "x",
    "threads",
    "bluesky",
    "facebook_pages",
)

_PLATFORM_DIR_VARS = {
    "mastodon": "MASTODON_BROWSER_DATA_DIR",
    "linkedin": "LINKEDIN_BROWSER_DATA_DIR",
    "x": "X_BROWSER_DATA_DIR",
    "threads": "THREADS_BROWSER_DATA_DIR",
    "bluesky": "BLUESKY_BROWSER_DATA_DIR",
    "facebook_pages": "FACEBOOK_PAGES_BROWSER_DATA_DIR",
}


@pytest.fixture
def clean_settings_env(monkeypatch):
    """Remove every settings variable so defaults are observable."""
    for name in _SETTINGS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------
# Settings: documented defaults, env precedence, per-platform resolution
# ---------------------------------------------------------------------------


def test_platform_registry_is_the_supported_nine():
    # The six browser platforms (parametrised below) plus API-only Farcaster,
    # Nostr and Lens.
    assert (*_PLATFORMS, "farcaster", "nostr", "lens") == PLATFORMS


def test_every_declared_platform_has_a_session_connector():
    assert CONNECTABLE_PLATFORMS == (
        "mastodon",
        "linkedin",
        "x",
        "threads",
        "bluesky",
        "facebook_pages",
        "farcaster",
        "nostr",
        "lens",
    )


def test_db_path_honors_autonomedia_db_path(clean_settings_env, monkeypatch, tmp_path):
    target = tmp_path / "custom.db"
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(target))

    assert settings_module.Settings().db_path == target


def test_browser_data_dir_honors_browser_data_dir(
    clean_settings_env, monkeypatch, tmp_path
):
    target = tmp_path / "profiles"

    monkeypatch.setenv("BROWSER_DATA_DIR", str(target))

    assert settings_module.Settings().browser_data_dir == target


@pytest.mark.parametrize("platform", _PLATFORMS)
def test_profile_dir_nests_under_browser_data_root(
    platform, clean_settings_env, monkeypatch, tmp_path
):
    root = tmp_path / "profiles"
    monkeypatch.setenv("BROWSER_DATA_DIR", str(root))

    assert settings_module.Settings().profile_dir(platform) == root / platform


@pytest.mark.parametrize("platform", _PLATFORMS)
def test_profile_dir_platform_override_beats_browser_data_root(
    platform, clean_settings_env, monkeypatch, tmp_path
):
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "root"))
    monkeypatch.setenv(_PLATFORM_DIR_VARS[platform], str(tmp_path / "own"))

    assert settings_module.Settings().profile_dir(platform) == tmp_path / "own"


@pytest.mark.parametrize("platform", _PLATFORMS)
def test_platform_url_honors_the_platform_specific_variable(
    platform, clean_settings_env, monkeypatch
):
    monkeypatch.setenv(f"{platform.upper()}_URL", "https://example.test/override")

    assert (
        settings_module.Settings().platform_url(platform)
        == "https://example.test/override"
    )


def test_platform_url_rejects_unknown_platform(clean_settings_env):
    with pytest.raises(ValueError):
        settings_module.Settings().platform_url("myspace")


def test_load_settings_reads_dotenv_once_per_process(monkeypatch):
    calls = []

    def fake_load_dotenv(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(settings_module, "load_dotenv", fake_load_dotenv)
    monkeypatch.setattr(settings_module, "_loaded", False, raising=False)

    first = settings_module.load_settings()
    second = settings_module.load_settings()

    assert isinstance(first, settings_module.Settings)
    assert isinstance(second, settings_module.Settings)
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# CLI: parser, dispatch, and the connect/revoke flows
# ---------------------------------------------------------------------------

connect_module = importlib.import_module("autonomedia.browser.connect")
session_module = importlib.import_module("autonomedia.browser.session")


@pytest.fixture
def cli_db(tmp_path, monkeypatch):
    """Point the CLI's database and profile root at throwaway paths."""
    database = importlib.import_module("autonomedia.core.database")
    database.close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "cli.db"))
    # init_db seeds one connection row per platform by probing its profile
    # directory, so the developer's real profiles must not leak into the rows.
    monkeypatch.setenv("BROWSER_DATA_DIR", str(tmp_path / "profiles"))
    database.init_db()
    try:
        yield database
    finally:
        database.close_connection()


def test_connect_parser_accepts_platform_and_handle():
    args = cli_main.parse_args(["connect", "x", "--handle", "@operator"])

    assert (args.command, args.platform, args.handle) == (
        "connect",
        "x",
        "@operator",
    )
    assert args.wait_seconds is None


def test_connect_parser_accepts_a_wait_window():
    args = cli_main.parse_args(
        ["connect", "threads", "--handle", "@operator", "--wait-seconds", "1800"]
    )

    assert args.wait_seconds == 1800.0


@pytest.mark.parametrize("platform", ["threads", "bluesky", "facebook_pages"])
def test_connect_parser_accepts_every_session_platform(platform):
    args = cli_main.parse_args(["connect", platform, "--handle", "@operator"])

    assert args.platform == platform


@pytest.mark.parametrize("platform", ["myspace", "mastodon.social"])
def test_connect_parser_rejects_unknown_platform(platform):
    with pytest.raises(SystemExit) as excinfo:
        cli_main.parse_args(["connect", platform])

    assert excinfo.value.code == 2


def test_main_exits_with_usage_error_for_unknown_connect_platform(monkeypatch):
    monkeypatch.setattr(cli_main, "load_settings", lambda: settings_module.settings)
    monkeypatch.setattr(cli_main, "configure_logging", lambda *args, **kwargs: None)

    with pytest.raises(SystemExit) as excinfo:
        cli_main.main(["connect", "myspace"])

    assert excinfo.value.code == 2


def test_main_dispatches_connect_to_the_session_flow(monkeypatch):
    dispatched = []

    async def fake_connect(platform, *, handle=None, wait_seconds=None):
        dispatched.append((platform, handle, wait_seconds))
        return {
            "platform": platform,
            "status": "green",
            "handle": handle,
            "verified_at": "t",
        }

    monkeypatch.setattr(cli_platforms, "connect", fake_connect)
    monkeypatch.setattr(cli_main, "load_settings", lambda: settings_module.settings)
    monkeypatch.setattr(cli_main, "configure_logging", lambda *args, **kwargs: None)

    cli_main.main(["connect", "mastodon", "--handle", "@operator"])
    cli_main.main(
        ["connect", "x", "--handle", "@operator", "--wait-seconds", "60"],
    )

    # The default window belongs to ``connect``: the CLI must not pass None.
    assert dispatched == [("mastodon", "@operator", None), ("x", "@operator", 60.0)]


@pytest.mark.parametrize(
    ("argv", "answer", "revoked"),
    [
        (["revoke", "x"], "n", False),
        (["revoke", "x"], "y", True),
        (["revoke", "x", "--yes"], None, True),
    ],
    ids=["declined", "confirmed", "flag"],
)
def test_main_revoke_requires_confirmation(monkeypatch, argv, answer, revoked):
    calls = []

    def fake_revoke(platform):
        calls.append(platform)
        return {"platform": platform, "status": "uninitialized"}

    def fake_input(prompt):
        assert answer is not None, "the --yes flag must not prompt"
        return answer

    monkeypatch.setattr(cli_platforms, "revoke", fake_revoke)
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(cli_main, "load_settings", lambda: settings_module.settings)
    monkeypatch.setattr(cli_main, "configure_logging", lambda *args, **kwargs: None)

    cli_main.main(argv)

    assert calls == (["x"] if revoked else [])


class _FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status


class _FakeRequest:
    """Records the server-side deck probe ``connect`` issues via the page."""

    def __init__(self, status: int, error: Exception | None = None) -> None:
        self.status = status
        self.error = error
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def get(self, url: str, **kwargs: object) -> _FakeResponse:
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return _FakeResponse(self.status)


class _FakePage:
    def __init__(
        self,
        events: list[str],
        *,
        request_status: int = 200,
        request_error: Exception | None = None,
        storage: dict[str, str] | None = None,
        probe_result: bool = False,
    ) -> None:
        self.events = events
        self.goto_calls: list[str] = []
        self.request = _FakeRequest(request_status, request_error)
        self.storage = storage or {}
        self.probe_result = probe_result
        self.evaluate_calls: list[str] = []

    async def goto(self, url: str) -> None:
        self.events.append("goto")
        self.goto_calls.append(url)

    async def evaluate(self, script: str, key: str | None = None) -> object:
        """Answer a keyed read from ``storage`` or a whole-page probe."""
        self.evaluate_calls.append(script)
        if key is None:
            return self.probe_result
        return self.storage.get(key)


class _FakeProviderContext:
    def __init__(
        self,
        events: list[str],
        page: _FakePage,
        pages: list[_FakePage],
        cookies: tuple[dict[str, str], ...] = (),
    ) -> None:
        self.events = events
        self.page = page
        self._pages = pages
        self._cookies = list(cookies)
        self.new_page_calls = 0

    @property
    def pages(self) -> list[_FakePage]:
        return self._pages

    async def new_page(self) -> _FakePage:
        self.new_page_calls += 1
        return self.page

    async def cookies(self) -> list[dict[str, str]]:
        return self._cookies

    async def __aenter__(self) -> "_FakeProviderContext":
        self.events.append("enter")
        return self

    async def __aexit__(self, *exc_info) -> bool:
        self.events.append("exit")
        return False


@pytest.mark.parametrize("platform", _PLATFORMS)
@pytest.mark.parametrize(
    "has_existing_page", [True, False], ids=["existing-page", "new-page"]
)
async def test_connect_records_green_session_and_connection(
    platform,
    has_existing_page,
    monkeypatch,
    tmp_path,
    clean_settings_env,
    cli_db,
):
    root = tmp_path / "profiles"
    monkeypatch.setenv("BROWSER_DATA_DIR", str(root))
    settings = settings_module.Settings()
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    events: list[str] = []
    # Mastodon hands every guest a session cookie, so a green result there must
    # come from the instance serving the signed-in deck gate (200), not the
    # cookie; linkedin/x still prove the login with their own cookie.
    # Bluesky keeps the signed-in account out of cookie reach, so the fake page
    # answers its shell probe instead; every other platform proves a cookie.
    page = _FakePage(events, probe_result=platform == "bluesky")
    context = _FakeProviderContext(
        events,
        page,
        [page] if has_existing_page else [],
        cookies=(
            (
                {
                    "name": connect_module.SESSION_COOKIES[platform][0],
                    "value": "live",
                },
            )
            if platform in connect_module.SESSION_COOKIES
            else ()
        ),
    )
    factory_calls: list[tuple[str, str]] = []

    def provider_factory(user_data_dir, *, task_id):
        # The profile must already exist before the browser provider opens it.
        assert Path(user_data_dir).is_dir()
        factory_calls.append((user_data_dir, task_id))
        return context

    record = await connect_module.connect(
        platform,
        handle="@operator",
        provider_factory=provider_factory,
        wait_seconds=5,
        poll_seconds=0,
        now=now,
    )

    profile_dir = root / platform
    assert record["status"] == GREEN
    assert record["handle"] == "@operator"
    assert record["verified_at"] == now.isoformat()
    assert factory_calls == [(str(profile_dir), f"connect-{platform}")]
    expected_url = connect_module.CONNECT_URLS.get(
        platform, settings.platform_url(platform)
    )
    assert page.goto_calls == [expected_url]
    assert context.new_page_calls == (0 if has_existing_page else 1)

    # The on-disk session, the live derivation and the stored row agree.
    assert session_module.read_session(profile_dir)["handle"] == "@operator"
    assert connect_module.connection_status(profile_dir, now=now) == GREEN
    stored = cli_db.get_connection(platform)
    assert stored["status"] == GREEN
    assert stored["last_check"] == now.isoformat()


@pytest.mark.parametrize("platform", _PLATFORMS)
async def test_connect_without_the_session_cookie_times_out_and_leaves_no_session(
    platform, monkeypatch, tmp_path, clean_settings_env, cli_db
):
    root = tmp_path / "profiles"
    monkeypatch.setenv("BROWSER_DATA_DIR", str(root))
    # Mastodon only greens on a 200 from the deck gate; a guest gets the 302.
    context = _FakeProviderContext([], _FakePage([], request_status=302), [])

    with pytest.raises(connect_module.ConnectTimeoutError):
        await connect_module.connect(
            platform,
            handle="@operator",
            provider_factory=lambda *args, **kwargs: context,
            wait_seconds=0,
            poll_seconds=0,
            now=datetime(2026, 1, 2, tzinfo=UTC),
        )

    assert session_module.read_session(root / platform) is None
    record = cli_db.get_connection(platform)
    assert record["status"] == UNINITIALIZED
    assert record["last_check"] is None


_MASTODON_GUEST_COOKIE = ({"name": "_mastodon_session", "value": "guest"},)


async def test_session_present_rejects_a_mastodon_guest():
    """The regression: every mastodon visitor gets a session cookie, so the
    instance's own deck gate decides instead."""
    page = _FakePage([], request_status=302)
    context = _FakeProviderContext([], page, [], cookies=_MASTODON_GUEST_COOKIE)

    assert (
        await connect_module.session_present(
            context, "mastodon", page, "https://mastodon.test/"
        )
        is False
    )
    assert page.request.calls == [
        (
            "https://mastodon.test/deck/",
            {
                "max_redirects": 0,
                "timeout": 10_000,
            },
        )
    ]


async def test_session_present_accepts_mastodon_when_the_deck_is_served(
    clean_settings_env,
):
    page = _FakePage([], request_status=200)
    context = _FakeProviderContext([], page, [], cookies=_MASTODON_GUEST_COOKIE)

    assert await connect_module.session_present(context, "mastodon", page) is True
    # No URL given: the probe targets the configured instance's deck.
    assert page.request.calls[0][0] == "https://mastodon.social/deck/"


async def test_session_present_treats_a_mastodon_probe_failure_as_signed_out():
    page = _FakePage([], request_error=RuntimeError("net::ERR_ABORTED"))
    context = _FakeProviderContext([], page, [], cookies=_MASTODON_GUEST_COOKIE)

    assert (
        await connect_module.session_present(
            context, "mastodon", page, "https://mastodon.test"
        )
        is False
    )


async def test_session_present_requires_a_page_to_verify_mastodon():
    page = _FakePage([], request_status=200)
    context = _FakeProviderContext([], page, [], cookies=_MASTODON_GUEST_COOKIE)

    assert await connect_module.session_present(context, "mastodon") is False
    assert page.request.calls == []


@pytest.mark.parametrize(
    ("platform", "cookies", "expected"),
    [
        pytest.param(
            "linkedin", ({"name": "li_at", "value": "live"},), True, id="linkedin-live"
        ),
        pytest.param(
            "linkedin", ({"name": "li_at", "value": ""},), False, id="linkedin-blank"
        ),
        pytest.param("linkedin", (), False, id="linkedin-missing"),
        pytest.param(
            "linkedin",
            ({"name": "auth_token", "value": "live"},),
            False,
            id="linkedin-foreign-cookie",
        ),
        pytest.param(
            "x", ({"name": "auth_token", "value": "live"},), True, id="x-live"
        ),
        pytest.param("x", ({"name": "auth_token", "value": ""},), False, id="x-blank"),
        pytest.param("x", (), False, id="x-missing"),
        pytest.param(
            "x", ({"name": "li_at", "value": "live"},), False, id="x-foreign-cookie"
        ),
    ],
)
async def test_session_present_requires_the_platform_cookie_for_linkedin_and_x(
    platform, cookies, expected
):
    page = _FakePage([], request_status=200)
    context = _FakeProviderContext([], page, [], cookies=cookies)

    assert await connect_module.session_present(context, platform) is expected
    assert page.request.calls == []


async def test_session_present_refuses_a_platform_without_a_declared_cookie():
    """A platform with no declared cookie and no dedicated probe has no way to
    prove a login: an unrelated cookie must never read as signed in."""
    page = _FakePage([], request_status=200)
    context = _FakeProviderContext(
        [], page, [], cookies=({"name": "datr", "value": "guest"},)
    )

    assert await connect_module.session_present(context, "myspace") is False


@pytest.mark.parametrize(
    ("platform", "cookies", "expected"),
    [
        pytest.param(
            "threads",
            ({"name": "sessionid", "value": "live"},),
            True,
            id="threads-live",
        ),
        pytest.param(
            "threads", ({"name": "sessionid", "value": ""},), False, id="threads-blank"
        ),
        pytest.param("threads", (), False, id="threads-missing"),
        pytest.param(
            "facebook_pages",
            ({"name": "c_user", "value": "42"},),
            True,
            id="facebook-live",
        ),
        pytest.param(
            "facebook_pages",
            ({"name": "datr", "value": "guest"},),
            False,
            id="facebook-guest",
        ),
    ],
)
async def test_session_present_reads_the_new_platforms_declared_cookie(
    platform, cookies, expected
):
    page = _FakePage([], request_status=200)
    context = _FakeProviderContext([], page, [], cookies=cookies)

    assert await connect_module.session_present(context, platform) is expected


@pytest.mark.parametrize("expected", [True, False])
async def test_session_present_trusts_the_bluesky_page_probe(expected):
    """bsky.app keeps its session in IndexedDB and the signed-in shell is the
    only thing page script can see, so the probe's answer is the signal."""
    page = _FakePage([], probe_result=expected)
    context = _FakeProviderContext([], page, [])

    assert await connect_module.session_present(context, "bluesky", page) is expected
    assert page.evaluate_calls == [connect_module.BLUESKY_SIGNED_IN_JS]


def test_bluesky_probe_checks_the_did_and_the_signed_in_navigation():
    script = connect_module.BLUESKY_SIGNED_IN_JS

    assert connect_module.BLUESKY_SUB_KEY in script
    assert connect_module.BLUESKY_DID_PREFIX in script
    assert all(name in script for name in connect_module.BLUESKY_SIGNED_IN_NAV)


async def test_session_present_needs_a_page_to_verify_bluesky():
    context = _FakeProviderContext([], _FakePage([]), [])

    assert await connect_module.session_present(context, "bluesky") is False


async def test_session_present_treats_a_bluesky_probe_failure_as_signed_out():
    class _BrokenPage(_FakePage):
        async def evaluate(self, script: str, key: str | None = None) -> object:
            raise RuntimeError("Execution context was destroyed")

    broken = _BrokenPage([])
    context = _FakeProviderContext([], broken, [])

    assert await connect_module.session_present(context, "bluesky", broken) is False


async def test_connect_never_greens_mastodon_from_the_guest_cookie_alone(
    monkeypatch, tmp_path, clean_settings_env, cli_db
):
    root = tmp_path / "profiles"
    monkeypatch.setenv("BROWSER_DATA_DIR", str(root))
    page = _FakePage([], request_status=302)
    context = _FakeProviderContext([], page, [], cookies=_MASTODON_GUEST_COOKIE)

    with pytest.raises(connect_module.ConnectTimeoutError):
        await connect_module.connect(
            "mastodon",
            handle="@operator",
            provider_factory=lambda *args, **kwargs: context,
            wait_seconds=0,
            poll_seconds=0,
            now=datetime(2026, 1, 2, tzinfo=UTC),
        )

    # The instance is what decides: the probe ran and the gate redirected the
    # guest away from the deck, so no session may be recorded.
    assert page.request.calls == [
        (
            "https://mastodon.social/deck/",
            {
                "max_redirects": 0,
                "timeout": 10_000,
            },
        )
    ]
    assert session_module.read_session(root / "mastodon") is None
    assert cli_db.get_connection("mastodon")["status"] == UNINITIALIZED


async def test_connect_rejects_a_blank_handle_before_opening_a_browser(
    monkeypatch, tmp_path, clean_settings_env
):
    root = tmp_path / "profiles"
    monkeypatch.setenv("BROWSER_DATA_DIR", str(root))
    factory_calls = []

    def provider_factory(*args, **kwargs):
        factory_calls.append((args, kwargs))
        raise AssertionError("no browser for a blank handle")

    with pytest.raises(ValueError):
        await connect_module.connect(
            "mastodon", handle="   ", provider_factory=provider_factory
        )

    assert factory_calls == []


def test_revoke_wipes_the_profile_and_resets_the_connection(
    monkeypatch, tmp_path, clean_settings_env, cli_db
):
    root = tmp_path / "profiles"
    monkeypatch.setenv("BROWSER_DATA_DIR", str(root))
    profile_dir = root / "x"
    profile_dir.mkdir(parents=True)
    (profile_dir / "profile-debris").write_text("local profile state")
    session_module.write_session(profile_dir, "@operator")
    assert connect_module.connection_status(profile_dir) == GREEN
    cli_db.upsert_connection("x", str(profile_dir), status=GREEN, last_check="t")

    record = connect_module.revoke("x")

    assert record["status"] == UNINITIALIZED
    assert not profile_dir.exists()
    assert cli_db.get_connection("x")["status"] == UNINITIALIZED
    assert connect_module.connection_status(profile_dir) == UNINITIALIZED


# ---------------------------------------------------------------------------
# Manual runner CLI: compose subcommands and aliases
# ---------------------------------------------------------------------------

_COMPOSE_ALIASES = ("compose", "compose-one-shot", "post", "post-one-shot")


@pytest.mark.parametrize("command", _COMPOSE_ALIASES)
def test_run_manual_parser_routes_every_compose_alias(command):
    run_manual = importlib.import_module("autonomedia.run_manual")

    args = run_manual.parse_args([command, "idea-1", "mastodon", "linkedin"])

    assert args.command == command
    assert args.idea_id == "idea-1"
    assert args.platforms == ["mastodon", "linkedin"]


def test_run_manual_parser_routes_approve_and_create():
    run_manual = importlib.import_module("autonomedia.run_manual")

    approve = run_manual.parse_args(["approve", "idea-1", "mastodon"])
    create = run_manual.parse_args(["create", "topic", "content", "mastodon"])

    assert (approve.command, approve.idea_id, approve.platform) == (
        "approve",
        "idea-1",
        "mastodon",
    )
    assert (create.command, create.topic, create.content) == (
        "create",
        "topic",
        "content",
    )


# ---------------------------------------------------------------------------
# Database path resolution
# ---------------------------------------------------------------------------


def test_db_path_prefers_autonomedia_db_path(clean_settings_env, monkeypatch, tmp_path):
    database = importlib.import_module("autonomedia.core.database")
    target = tmp_path / "override.db"
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(target))

    assert database._db_path() == str(target)


def test_db_path_falls_back_to_the_settings_default(clean_settings_env):
    database = importlib.import_module("autonomedia.core.database")

    assert database._db_path() == str(database.settings.db_path)


# ---------------------------------------------------------------------------
# Manual runner CLI: one-shot compose delegates to the scheduler
# ---------------------------------------------------------------------------


async def test_run_manual_composes_with_the_settings_profile(
    monkeypatch, tmp_path, clean_settings_env, run_db
):
    run_manual = importlib.import_module("autonomedia.run_manual")
    scheduler = importlib.import_module("autonomedia.scheduler")
    root = tmp_path / "profiles"
    monkeypatch.setenv("BROWSER_DATA_DIR", str(root))
    settings = settings_module.Settings()
    monkeypatch.setattr(scheduler.compose, "settings", settings)
    idea_id = run_db.store_idea("topic", "Base content.", ["linkedin"])
    # The database recorded the profile before this root was set; point the
    # row at it, then sign in there (never the operator's real profiles).
    run_db.upsert_connection(
        "linkedin", str(settings.profile_dir("linkedin")), status=UNINITIALIZED
    )
    session_module.write_session(settings.profile_dir("linkedin"), "@operator")

    captured = {}

    class FakeHandler:
        def __init__(self, browser_data_dir, *, task_id=None):
            captured["browser_data_dir"] = browser_data_dir
            captured["task_id"] = task_id

        async def compose(self, text, options=None):
            captured["text"] = text
            return {"status": "composed"}

    monkeypatch.setitem(scheduler.HANDLERS, "linkedin", FakeHandler)

    await run_manual.compose_one_shot(idea_id, ["linkedin"])

    assert Path(captured["browser_data_dir"]) == settings.profile_dir("linkedin")
    assert captured["task_id"] == idea_id
    assert captured["text"] == "Base content."
    assert [row["status"] for row in run_db.get_post_history(idea_id)] == ["composed"]


@pytest.fixture
def run_db(tmp_path, monkeypatch):
    """Throwaway database for the one-shot compose path."""
    database = importlib.import_module("autonomedia.core.database")
    database.close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "compose.db"))
    database.init_db()
    try:
        yield database
    finally:
        database.close_connection()


# ---------------------------------------------------------------------------
# Packaging entry points
# ---------------------------------------------------------------------------

EXPECTED_CONSOLE_SCRIPTS = {
    "autonomedia-serve": ("autonomedia.web.main", "main"),
    "autonomedia-scheduler": ("autonomedia.scheduler.__main__", "main"),
    "autonomedia-ideas": ("autonomedia.cli.main", "main"),
}


def test_console_scripts_point_at_importable_callables():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    scripts = pyproject["project"]["scripts"]

    for script_name, (module_name, attribute) in EXPECTED_CONSOLE_SCRIPTS.items():
        assert scripts[script_name] == f"{module_name}:{attribute}"
        target = getattr(importlib.import_module(module_name), attribute)
        assert callable(target)


# ---------------------------------------------------------------------------
# Operator docs / justfile
# ---------------------------------------------------------------------------

_ENV_EXAMPLE_KEYS = {
    "AUTONOMEDIA_DB_PATH",
    "BROWSER_DATA_DIR",
    "MASTODON_URL",
    "LINKEDIN_URL",
    "X_URL",
    "FREELLMAPI_API_KEY",
}

# The only secret the runtime reads; the example must ship it empty.
_SECRET_ENV_KEYS = {
    "FREELLMAPI_API_KEY",
}


def _parse_dotenv_lines(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = stripped.partition("=")
        assert separator, f"malformed line in {path}: {line!r}"
        values[key.strip()] = value.strip().strip("'\"")
    return values


def test_env_example_lists_every_variable_and_keeps_secrets_empty():
    values = _parse_dotenv_lines(ROOT / ".env.example")

    missing = _ENV_EXAMPLE_KEYS - values.keys()
    assert not missing, f".env.example is missing: {sorted(missing)}"
    for key in _SECRET_ENV_KEYS:
        assert values[key] == "", f".env.example leaks a value for {key}"


def test_env_example_advertises_no_auth_tokens():
    """Publishing is gone, so no auth-token variable may be advertised."""
    values = _parse_dotenv_lines(ROOT / ".env.example")

    assert [key for key in values if "AUTH" in key and "TOKEN" in key] == []


JUST = shutil.which("just")


def _just_dry_run(recipe: str, *args: str) -> str:
    assert JUST, "the `just` CLI is required to verify recipe behavior"
    result = subprocess.run(
        [
            JUST,
            "--justfile",
            str(ROOT / "justfile"),
            "--working-directory",
            str(ROOT),
            "--dry-run",
            recipe,
            *args,
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout
    # `just --dry-run` echoes the rendered command on stderr.
    return result.stdout


_FORBIDDEN_JUST_LITERALS = (
    "Test Topic",
    "Test Content",
    "test-id",
    "--idea-id",
    "--platforms",
)


@pytest.mark.parametrize(
    ("recipe", "args", "expected_command"),
    [
        pytest.param(
            "create-idea",
            ("topic-sentinel", "content-sentinel", "mastodon"),
            r"run_manual\s+create\s+[\"']?topic-sentinel[\"']?\s+"
            r"[\"']?content-sentinel[\"']?\s+[\"']?mastodon[\"']?",
            id="create-idea-forwards-all-arguments",
        ),
        pytest.param(
            "create-idea",
            ("topic-sentinel", "content-sentinel"),
            r"run_manual\s+create\s+[\"']?topic-sentinel[\"']?\s+"
            r"[\"']?content-sentinel[\"']?\s+[\"']?mastodon[\"']?",
            id="create-idea-defaults-platform-to-mastodon",
        ),
        pytest.param(
            "approve",
            ("idea-sentinel", "linkedin"),
            r"run_manual\s+approve\s+[\"']?idea-sentinel[\"']?\s+"
            r"[\"']?linkedin[\"']?",
            id="approve-forwards-idea-and-platform",
        ),
        pytest.param(
            "compose-one-shot",
            ("idea-sentinel", "mastodon linkedin"),
            r"run_manual\s+compose\s+[\"']?idea-sentinel[\"']?\s+"
            r"[\"']?mastodon\s+linkedin[\"']?",
            id="compose-one-shot-forwards-idea-and-platforms",
        ),
        pytest.param(
            "connect",
            ("x",),
            r"(autonomedia(?:\.cli(?:\.main)?)?|autonomedia-ideas)\s+connect\s+"
            r"[\"']?x[\"']?",
            id="connect-forwards-platform",
        ),
    ],
)
def test_just_recipes_forward_arguments_without_hardcoded_values(
    recipe, args, expected_command
):
    output = _just_dry_run(recipe, *args)

    assert re.search(expected_command, output), output
    for literal in _FORBIDDEN_JUST_LITERALS:
        assert literal not in output, f"{recipe} still hardcodes {literal!r}"
