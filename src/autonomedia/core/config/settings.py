"""Runtime settings.

Boot values (paths, host, port, secrets) come from the environment. Operator
settings resolve through ``registry`` (saved > environment > default).

``load_settings()`` is the single dotenv bootstrap: process entrypoints call it
once and everything else reads the ``settings`` singleton. It reads the
project's ``.env``, then the operator's home ``~/.env`` for the names ownwire
documents in ``.env.example`` only (other keys there stay out of the process).
A value already in the environment wins, then the project file, then home.
Values are resolved lazily, so tests can change the environment without
re-importing.
"""

import json
import os
import re
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

from . import registry
from .platforms import PLATFORM_META

# src/autonomedia/core/config/settings.py -> repository root. Default and
# relative paths hang off it, so a process started from any directory (a
# login agent starts in /) opens the same database, profiles and screenshots.
PROJECT_ROOT = Path(__file__).resolve().parents[4]

DEFAULT_DB_PATH = Path("runtime/autonomedia.db")
DEFAULT_BROWSER_DATA_DIR = Path("runtime/browser_profiles")
DEFAULT_LOG_FILE = Path("storage/logs/autonomedia.jsonl")
DEFAULT_LOG_MAX_MB = 10
DEFAULT_LOG_BACKUPS = 5
LOG_FILE_OFF = frozenset({"", "off", "none", "0", "false"})


def _positive_int(name: str, default: int) -> int:
    """A positive integer from the environment; anything else is the default."""
    try:
        value = int(os.getenv(name, "").strip())
    except ValueError:
        return default
    return value if value > 0 else default


def project_path(value: str | Path) -> Path:
    """An absolute path; a relative one is taken from the project root."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


_DEFAULT_URLS = {name: spec.login_url for name, spec in PLATFORM_META.items()}


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class Settings:
    """Resolved configuration for one process environment."""

    @property
    def host(self) -> str:
        """Bind address; loopback so nothing off this machine reaches the API."""
        return os.getenv("AUTONOMEDIA_HOST", "127.0.0.1").strip() or "127.0.0.1"

    @property
    def socket_path(self) -> Path | None:
        """``AUTONOMEDIA_SOCKET``: serve on this Unix socket and on no port.

        For a server that other programs share: only who may open the file's
        private folder reaches the API, which has no login (M44S1).
        """
        raw = os.getenv("AUTONOMEDIA_SOCKET", "").strip()
        return project_path(raw) if raw else None

    @property
    def allow_remote_bind(self) -> bool:
        """``AUTONOMEDIA_ALLOW_REMOTE_BIND=1``: serve on a non-loopback host.

        The API has no login, so without this opt-in ``autonomedia`` refuses
        to bind beyond loopback.
        """
        word = os.getenv("AUTONOMEDIA_ALLOW_REMOTE_BIND", "").strip().lower()
        return word in registry.TRUE_WORDS

    @property
    def api_docs(self) -> bool:
        """``AUTONOMEDIA_API_DOCS=1`` serves ``/docs`` and ``/openapi.json``.

        Off by default: the schema maps every route of a login-less API.
        """
        word = os.getenv("AUTONOMEDIA_API_DOCS", "").strip().lower()
        return word in registry.TRUE_WORDS

    @property
    def port(self) -> int:
        """API port from ``AUTONOMEDIA_PORT``; default 8000."""
        return int(os.getenv("AUTONOMEDIA_PORT", "8000"))

    @property
    def allowed_hosts(self) -> set[str]:
        """Host header names served: loopback plus ``AUTONOMEDIA_ALLOWED_HOSTS``."""
        extra = os.getenv("AUTONOMEDIA_ALLOWED_HOSTS", "")
        return set(LOOPBACK_HOSTS) | {
            name.strip().lower() for name in extra.split(",") if name.strip()
        }

    @property
    def db_path(self) -> Path:
        """SQLite path from ``AUTONOMEDIA_DB_PATH``; default ``runtime/autonomedia.db``.

        ``:memory:`` is kept as is; a relative path is taken from the project root.
        """
        raw = os.getenv("AUTONOMEDIA_DB_PATH", str(DEFAULT_DB_PATH))
        return Path(raw) if raw == ":memory:" else project_path(raw)

    @property
    def media_dir(self) -> Path:
        """Stored images (M32S1): ``media/`` beside the database file.

        Beside the database so a test's temporary database keeps its images
        in the same temporary folder; ``:memory:`` uses ``runtime/media``.
        """
        db = self.db_path
        base = (
            project_path(DEFAULT_DB_PATH).parent if str(db) == ":memory:" else db.parent
        )
        return base / "media"

    @property
    def launched_by(self) -> str:
        """Who started this process: ``launchd`` (the login agent), ``command``
        (``autonomedia-ideas start``), else ``hand``."""
        return os.getenv("AUTONOMEDIA_LAUNCHED_BY", "").strip() or "hand"

    @property
    def log_file(self) -> Path | None:
        """The runtime's JSONL log; ``AUTONOMEDIA_LOG_FILE=off`` disables it.

        Boot value, not a registry setting: logging starts before the database.
        """
        raw = os.getenv("AUTONOMEDIA_LOG_FILE", str(DEFAULT_LOG_FILE))
        if raw.strip().lower() in LOG_FILE_OFF:
            return None
        return project_path(raw.strip())

    @property
    def log_max_bytes(self) -> int:
        """Log rotation size in bytes from ``AUTONOMEDIA_LOG_MAX_MB``; default 10 MB."""
        return _positive_int("AUTONOMEDIA_LOG_MAX_MB", DEFAULT_LOG_MAX_MB) * 1024 * 1024

    @property
    def log_backups(self) -> int:
        """Rotated log files kept, from ``AUTONOMEDIA_LOG_BACKUPS``; default 5."""
        return _positive_int("AUTONOMEDIA_LOG_BACKUPS", DEFAULT_LOG_BACKUPS)

    @property
    def browser_data_dir(self) -> Path:
        """Root of browser profiles, from ``BROWSER_DATA_DIR``.

        Default ``runtime/browser_profiles``.
        """
        return project_path(
            os.getenv("BROWSER_DATA_DIR", str(DEFAULT_BROWSER_DATA_DIR))
        )

    def platform_url(self, platform: str) -> str:
        """The platform's login URL; ``<PLATFORM>_URL`` overrides the built-in one.

        Args:
            platform: A platform name from ``PLATFORM_META``.

        Returns:
            The URL from the environment, else the platform's default login URL.

        Raises:
            ValueError: If ``platform`` is not a known platform.
        """
        if platform not in _DEFAULT_URLS:
            raise ValueError(f"Unknown platform: {platform}")
        given = os.getenv(f"{platform.upper()}_URL", "").strip()
        if given:
            return given
        if platform == "mastodon":
            instance = self.stored_credential("mastodon", "instance")
            if instance:
                return f"https://{instance}"
        return _DEFAULT_URLS[platform]

    def stored_credential(self, platform: str, key: str) -> str:
        """One value from ``runtime/api_tokens/<platform>.json``; empty if none.

        The connect flow (M28) writes these files (0600); an ``.env`` value
        always wins over a stored one.
        """
        path = self.db_path.parent / "api_tokens" / f"{platform}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        value = data.get(key) if isinstance(data, dict) else None
        return str(value).strip() if value else ""

    def profile_dir(self, platform: str) -> Path:
        """The browser profile directory for one platform.

        Args:
            platform: Platform name; not checked against the known platforms.

        Returns:
            ``<PLATFORM>_BROWSER_DATA_DIR`` when set, else
            ``browser_data_dir / platform``.
        """
        override = os.getenv(f"{platform.upper()}_BROWSER_DATA_DIR")
        if override:
            return project_path(override)
        return self.browser_data_dir / platform

    # --- Operator settings: resolved by the registry (saved > env > default) ---
    @property
    def theme(self) -> str:
        """The dashboard's colours; registry ``theme`` (M50S5)."""
        return str(registry.get("theme"))

    @property
    def timezone(self) -> str:
        """IANA timezone name; registry ``timezone`` (no env var); default ``UTC``."""
        return str(registry.get("timezone"))

    @property
    def posting_windows(self) -> str:
        """Local times the scheduler may publish, from ``POSTING_WINDOWS``.

        Default ``09:00-11:00, 13:00-14:00, 18:00-20:00, 23:00-01:00``.
        """
        return str(registry.get("posting_windows"))

    @property
    def sched_spread_minutes(self) -> float:
        """How irregular posting times are; ``SCHED_SPREAD_MINUTES``, default 40."""
        return float(registry.get("sched_spread_minutes"))

    @property
    def confidence_familiar_reviewed(self) -> int:
        """Confidence band threshold ``confidence_familiar_reviewed`` (M31S1)."""
        return int(registry.get("confidence_familiar_reviewed"))

    @property
    def confidence_familiar_unchanged_pct(self) -> int:
        """Confidence band threshold ``confidence_familiar_unchanged_pct`` (M31S1)."""
        return int(registry.get("confidence_familiar_unchanged_pct"))

    @property
    def confidence_trusted_reviewed(self) -> int:
        """Confidence band threshold ``confidence_trusted_reviewed`` (M31S1)."""
        return int(registry.get("confidence_trusted_reviewed"))

    @property
    def confidence_trusted_days(self) -> int:
        """Confidence band threshold ``confidence_trusted_days`` (M31S1)."""
        return int(registry.get("confidence_trusted_days"))

    @property
    def confidence_trusted_unchanged_pct(self) -> int:
        """Confidence band threshold ``confidence_trusted_unchanged_pct`` (M31S1)."""
        return int(registry.get("confidence_trusted_unchanged_pct"))

    @property
    def confidence_trusted_recent(self) -> int:
        """Confidence band threshold ``confidence_trusted_recent`` (M31S1)."""
        return int(registry.get("confidence_trusted_recent"))

    @property
    def confidence_delegated_days(self) -> int:
        """Delegated-band setting ``confidence_delegated_days`` (M31S2)."""
        return int(registry.get("confidence_delegated_days"))

    @property
    def confidence_daily_cap(self) -> int:
        """Delegated-band setting ``confidence_daily_cap`` (M31S2)."""
        return int(registry.get("confidence_daily_cap"))

    @property
    def confidence_veto_hours(self) -> int:
        """Delegated-band setting ``confidence_veto_hours`` (M31S2)."""
        return int(registry.get("confidence_veto_hours"))

    @property
    def declared_breaks(self) -> tuple[str, ...]:
        """Declared breaks (``YYYY-MM-DD..YYYY-MM-DD``) for the streak (M29S3)."""
        return tuple(registry.get("declared_breaks"))

    @property
    def rewrite_hints(self) -> dict[str, str]:
        """Operator notes per platform for model rewrites (M29S3)."""
        return dict(registry.get("rewrite_hints"))

    @property
    def show_progress(self) -> bool:
        """Whether the dashboard shows the setup strip and quests (M29S2)."""
        return bool(registry.get("show_progress"))

    @property
    def publish_enabled(self) -> bool:
        """Kill switch for the only irreversible action; off by default."""
        return bool(registry.get("publish_enabled"))

    @property
    def site_url(self) -> str:
        """The operator's website as ``https://host``; empty: none (M42)."""
        return str(registry.get("site_url"))

    @property
    def site_repository(self) -> str:
        """The website's repository on GitHub, ``owner/name``; empty: none (M43S3)."""
        return str(registry.get("site_repository"))

    @property
    def telegram_bot_token(self) -> str:
        """The operator's own bot, ``TELEGRAM_BOT_TOKEN``; empty if unset (M45)."""
        return os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

    @property
    def site_github_token(self) -> str:
        """GitHub token for that repository, ``SITE_GITHUB_TOKEN``; empty if unset."""
        return os.getenv("SITE_GITHUB_TOKEN", "").strip()

    @property
    def telegram_questions(self) -> bool:
        """Whether the daily question also goes to the operator's bot (M45S4)."""
        return bool(registry.get("telegram_questions"))

    @property
    def telegram_alerts(self) -> bool:
        """Whether the bot says when something needs the operator (M45S4)."""
        return bool(registry.get("telegram_alerts"))

    @property
    def telegram_approvals(self) -> bool:
        """Whether drafts can be approved with the bot's buttons (M45S5)."""
        return bool(registry.get("telegram_approvals"))

    @property
    def questions_enabled(self) -> bool:
        """Whether ownwire asks the operator a question a day (M41S2)."""
        return bool(registry.get("questions_enabled"))

    @property
    def question_hour(self) -> int:
        """Local hour of the day from which the question is asked."""
        return int(registry.get("question_hour"))

    @property
    def question_language(self) -> str:
        """Language of the questions: ``en`` or ``tr``."""
        return str(registry.get("question_language"))

    @property
    def question_opinions(self) -> tuple[str, ...]:
        """The operator's own questions; empty means ownwire's list."""
        return tuple(registry.get("question_opinions"))

    @property
    def brand_stale_days(self) -> int:
        """Days after which a manual brand handle check is considered stale."""
        return int(registry.get("brand_stale_days"))

    @property
    def publish_min_interval_seconds(self) -> float:
        """Seconds between publish attempts per platform.

        Env ``PUBLISH_MIN_INTERVAL_SECONDS``; default 30.
        """
        return float(registry.get("publish_min_interval_seconds"))

    @property
    def session_max_age_hours(self) -> int:
        """Hours a login counts as verified.

        Env ``AUTONOMEDIA_SESSION_MAX_AGE_HOURS``; default 24.
        """
        return int(registry.get("session_max_age_hours"))

    @property
    def publishable_platforms(self) -> frozenset[str]:
        """Platforms whose live publish handler is enabled.

        Defaults to Mastodon. Add a platform only after its composer and
        publish evidence passed one supervised real post.
        """
        return frozenset(registry.get("publishable_platforms"))

    @property
    def scheduler_mode(self) -> str:
        """``off``, ``dry`` or ``live``; off means no scheduler loop acts."""
        return str(registry.get("scheduler_mode"))

    @property
    def sched_platform_caps(self) -> dict[str, int]:
        """Per-platform daily published cap."""
        return dict(registry.get("sched_platform_caps"))

    @property
    def sched_min_gap_minutes(self) -> float:
        """Minutes between posts on one platform.

        Env ``SCHED_MIN_GAP_MINUTES``; default 90.
        """
        return float(registry.get("sched_min_gap_minutes"))

    @property
    def sched_global_gap_minutes(self) -> float:
        """Minutes between any two posts; ``SCHED_GLOBAL_GAP_MINUTES``, default 15."""
        return float(registry.get("sched_global_gap_minutes"))

    @property
    def sched_link_window_hours(self) -> float:
        """Hours a posted link blocks a repeat.

        Env ``SCHED_LINK_WINDOW_HOURS``; default 72.
        """
        return float(registry.get("sched_link_window_hours"))

    @property
    def sched_link_window_scope(self) -> str:
        """Which publishes claim a link: global (default), idea, or platform."""
        return str(registry.get("sched_link_window_scope"))

    @property
    def sched_soft_pool(self) -> int:
        """Approved contents per platform below which the queue warns.

        Env ``SCHED_SOFT_POOL``; default 10.
        """
        return int(registry.get("sched_soft_pool"))

    @property
    def sched_max_interval_days(self) -> float:
        """Longest idea repeat interval in days.

        Env ``SCHED_MAX_INTERVAL_DAYS``; default 112.
        """
        return float(registry.get("sched_max_interval_days"))

    @property
    def refresh_lead_days(self) -> int:
        """Days before a return that its refreshed text is written (M36S3).

        Saved setting only (no env var); default 4, 0 is off.
        """
        return int(registry.get("refresh_lead_days"))

    @property
    def variant_reserve(self) -> int:
        """Unpublished variants kept per recurring idea and platform.

        Saved setting only (no env var); default 0: the refresh writes instead.
        """
        return int(registry.get("variant_reserve"))

    @property
    def similarity_threshold(self) -> float:
        """Similarity (0-1) above which a reserve rewrite is rejected.

        Saved setting only (no env var); default 0.85.
        """
        return float(registry.get("similarity_threshold"))

    @property
    def rewrite_per_hour(self) -> int:
        """Most reserve rewrites requested per hour; no env var, default 12."""
        return int(registry.get("rewrite_per_hour"))

    @property
    def recurring_max_gap_days(self) -> float:
        """Longest gap in days for a recurring idea per platform.

        Saved setting only (no env var); default 30.
        """
        return float(registry.get("recurring_max_gap_days"))

    @property
    def sched_tick_seconds(self) -> float:
        """Seconds between scheduler loop wake-ups.

        Env ``SCHED_TICK_SECONDS``; default 60.
        """
        return float(registry.get("sched_tick_seconds"))

    @property
    def backups_keep(self) -> int:
        """Newest database backups kept; ``AUTONOMEDIA_BACKUPS_KEEP``, default 14."""
        return int(registry.get("backups_keep"))

    @property
    def events_days(self) -> int:
        """Days events stay in the database before archiving.

        Env ``AUTONOMEDIA_EVENTS_DAYS``; default 365.
        """
        return int(registry.get("events_days"))

    @property
    def screenshots_days(self) -> int:
        """Days screenshots are kept; ``AUTONOMEDIA_SCREENSHOTS_DAYS``, default 90."""
        return int(registry.get("screenshots_days"))

    @property
    def compose_hold_seconds(self) -> float:
        """Seconds a composer check keeps the draft on screen.

        Env ``COMPOSE_HOLD_SECONDS``; default 5.
        """
        return float(registry.get("compose_hold_seconds"))

    @property
    def api_platforms(self) -> frozenset[str]:
        """Platforms that post through their official API.

        Saved setting only (no env var); default empty.
        """
        return frozenset(registry.get("api_platforms"))

    # Official-API credentials: secrets, so .env only, never settings.
    @property
    def mastodon_access_token(self) -> str:
        """Mastodon API token: ``MASTODON_ACCESS_TOKEN``, else the connect flow's
        stored token; empty when neither is set."""
        return os.getenv("MASTODON_ACCESS_TOKEN", "").strip() or (
            self.stored_credential("mastodon", "access_token")
        )

    @property
    def bluesky_handle(self) -> str:
        """Bluesky handle from ``BLUESKY_HANDLE``, leading ``@`` removed.

        Empty when unset.
        """
        return os.getenv("BLUESKY_HANDLE", "").strip().lstrip("@")

    @property
    def bluesky_app_password(self) -> str:
        """Bluesky app password from ``BLUESKY_APP_PASSWORD``; empty when unset."""
        return os.getenv("BLUESKY_APP_PASSWORD", "").strip()

    @property
    def bluesky_pds_url(self) -> str:
        """Bluesky PDS from ``BLUESKY_PDS_URL``, no trailing slash.

        Default ``https://bsky.social``.
        """
        url = os.getenv("BLUESKY_PDS_URL", "").strip() or "https://bsky.social"
        return url.rstrip("/")

    @property
    def threads_access_token(self) -> str:
        """Threads API token from ``THREADS_ACCESS_TOKEN``; empty when unset."""
        return os.getenv("THREADS_ACCESS_TOKEN", "").strip()

    @property
    def threads_app_id(self) -> str:
        """Threads app id from ``THREADS_APP_ID`` (for the connect flow).

        Empty when unset.
        """
        return os.getenv("THREADS_APP_ID", "").strip()

    @property
    def threads_redirect_uri(self) -> str:
        """The redirect URI registered in the Threads app, from
        ``THREADS_REDIRECT_URI``; empty when unset (the connect flow asks)."""
        return os.getenv("THREADS_REDIRECT_URI", "").strip()

    @property
    def threads_app_secret(self) -> str:
        """Threads app secret from ``THREADS_APP_SECRET``; empty when unset."""
        return os.getenv("THREADS_APP_SECRET", "").strip()

    @property
    def neynar_api_key(self) -> str:
        """Neynar (Farcaster) API key from ``NEYNAR_API_KEY``; empty when unset."""
        return os.getenv("NEYNAR_API_KEY", "").strip()

    @property
    def neynar_signer_uuid(self) -> str:
        """Neynar signer UUID: ``NEYNAR_SIGNER_UUID``, else the connect flow's
        stored signer; empty when neither is set."""
        return os.getenv("NEYNAR_SIGNER_UUID", "").strip() or (
            self.stored_credential("farcaster", "signer_uuid")
        )

    @property
    def nostr_secret_key(self) -> str:
        """Nostr secret key from ``NOSTR_SECRET_KEY``; empty when unset."""
        return os.getenv("NOSTR_SECRET_KEY", "").strip()

    @property
    def nostr_relays(self) -> str:
        """Comma-separated Nostr relays from ``NOSTR_RELAYS``; empty when unset."""
        return os.getenv("NOSTR_RELAYS", "").strip()

    @property
    def lens_app_address(self) -> str:
        """Lens app address from ``LENS_APP_ADDRESS``; empty when unset."""
        return os.getenv("LENS_APP_ADDRESS", "").strip()

    @property
    def buffer_api_key(self) -> str:
        """Buffer API key from ``BUFFER_API_KEY``; empty when unset."""
        return os.getenv("BUFFER_API_KEY", "").strip()

    @property
    def buffer_channels(self) -> str:
        """``platform=channel id`` pairs, comma-separated, from ``BUFFER_CHANNELS``."""
        return os.getenv("BUFFER_CHANNELS", "").strip()

    @property
    def engagement_interval_minutes(self) -> int:
        """Minutes between engagement reads (0 stops them).

        Saved setting only (no env var); default 120.
        """
        return int(registry.get("engagement_interval_minutes"))

    @property
    def engagement_window_days(self) -> int:
        """Days after publishing that engagement is refreshed.

        Saved setting only (no env var); default 14.
        """
        return int(registry.get("engagement_window_days"))

    @property
    def research_sources(self) -> frozenset[str]:
        """Sources a research run reads; no env var, default all six sources."""
        return frozenset(registry.get("research_sources"))

    @property
    def research_terms(self) -> tuple[str, ...]:
        """Extra Google News search terms; no env var, default none."""
        return tuple(registry.get("research_terms"))

    @property
    def research_subreddits(self) -> tuple[str, ...]:
        """Subreddits read by research; no env var, default none."""
        return tuple(registry.get("research_subreddits"))

    @property
    def research_region(self) -> str:
        """Research country code, upper-cased; no env var, default ``US``."""
        return str(registry.get("research_region")).upper()

    @property
    def research_language(self) -> str:
        """Google News language code, lower-cased; no env var, default ``en``."""
        return str(registry.get("research_language")).lower()

    @property
    def research_mastodon_instance(self) -> str:
        """Host whose public trends are read.

        Saved setting only (no env var); default ``mastodon.social``.
        """
        return str(registry.get("research_mastodon_instance"))

    @property
    def research_items_per_source(self) -> int:
        """Most items kept per source in one run; no env var, default 30."""
        return int(registry.get("research_items_per_source"))

    @property
    def llm_enabled(self) -> bool:
        """Kill switch for the model rewrite; ``off`` renders the idea verbatim."""
        return bool(registry.get("llm_enabled"))

    @property
    def freellmapi_base_url(self) -> str:
        """OpenAI-compatible gateway; this machine unless the operator names one."""
        return (
            os.getenv("FREELLMAPI_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or "http://localhost:3001/v1"
        )

    @property
    def freellmapi_api_key(self) -> str:
        """Gateway key: ``FREELLMAPI_API_KEY``; empty when unset.

        ``OPENAI_API_KEY`` is used only as a pair with ``OPENAI_BASE_URL``:
        when the gateway URL comes from ``OPENAI_BASE_URL`` (and
        ``FREELLMAPI_BASE_URL`` is unset), the operator chose the standard
        OpenAI-style variables on purpose. Otherwise a shell's
        ``OPENAI_API_KEY`` is never sent to the local gateway (audit A15).
        """
        own = os.getenv("FREELLMAPI_API_KEY")
        if own:
            return own
        if not os.getenv("FREELLMAPI_BASE_URL") and os.getenv("OPENAI_BASE_URL"):
            return os.getenv("OPENAI_API_KEY") or ""
        return ""

    @property
    def freellmapi_model(self) -> str:
        """Model name sent to the gateway; ``FREELLMAPI_MODEL``, default ``auto``."""
        return str(registry.get("freellmapi_model"))

    @property
    def blossom_server(self) -> str:
        """Blossom server for public image hosting (M34)."""
        return str(registry.get("blossom_server")).strip()

    @property
    def freellmapi_vision_model(self) -> str:
        """Model for alt-text drafts (M32S1); empty means no AI alt text."""
        return str(registry.get("freellmapi_vision_model")).strip()

    @property
    def freellmapi_reasoning_effort(self) -> str:
        """Reasoning effort sent to the gateway.

        Env ``FREELLMAPI_REASONING_EFFORT``; default ``low``.
        """
        return str(registry.get("freellmapi_reasoning_effort"))

    # Legacy uppercase names kept for platform handlers written against them.
    @property
    def BASE_BROWSER_DATA_DIR(self) -> str:
        """Legacy alias: ``browser_data_dir`` as a string."""
        return str(self.browser_data_dir)

    @property
    def MASTODON_URL(self) -> str:
        """Legacy alias: ``platform_url("mastodon")``."""
        return self.platform_url("mastodon")

    @property
    def LINKEDIN_URL(self) -> str:
        """Legacy alias: ``platform_url("linkedin")``."""
        return self.platform_url("linkedin")

    @property
    def X_URL(self) -> str:
        """Legacy alias: ``platform_url("x")``."""
        return self.platform_url("x")


settings = Settings()

_loaded = False


_DOCUMENTED = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=", re.MULTILINE)


def documented_names() -> frozenset[str]:
    """Every variable ``.env.example`` names, commented examples included."""
    try:
        text = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    except OSError:
        return frozenset()
    return frozenset(_DOCUMENTED.findall(text))


def home_env_path() -> Path:
    """The operator's shared env file; ``AUTONOMEDIA_HOME_ENV`` moves it."""
    override = os.getenv("AUTONOMEDIA_HOME_ENV", "").strip()
    return Path(override).expanduser() if override else Path.home() / ".env"


def load_home_env(path: Path | None = None) -> list[str]:
    """Fill unset documented names from the home env file; return their names."""
    source = path or home_env_path()
    if not source.is_file():
        return []
    wanted = documented_names()
    taken: list[str] = []
    for name, value in dotenv_values(source).items():
        if name in wanted and value is not None and name not in os.environ:
            os.environ[name] = value
            taken.append(name)
    return sorted(taken)


def load_settings() -> Settings:
    """Load the env files once per process and return the settings singleton."""
    global _loaded
    if not _loaded:
        load_dotenv(PROJECT_ROOT / ".env")
        load_home_env()
        _loaded = True
    return settings
