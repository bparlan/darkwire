"""The settings registry: every operator-tunable value, declared once.

One ``SettingSpec`` drives validation, the ``/api/settings`` payload, the
Settings page (generated from that payload), the ``settings`` CLI and the
``Settings`` properties the runtime reads. Adding a setting is one entry here
plus, when its environment name is new, one line in ``.env.example``.

Resolution, highest first:

1. ``AUTONOMEDIA_SAFE_MODE`` — forces ``publish_enabled`` off; the brake that
   still works when the database or the UI is wrong.
2. saved — the ``settings`` table, written from the UI or CLI.
3. environment — the spec's ``env`` name, parsed leniently: a bad value logs a
   warning and falls back, it never crashes the runtime.
4. the code default.

Boot-time values (paths, host, port, secrets) are not settings; they stay in
``.env`` and are read by ``Settings`` directly.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from autonomedia.core.netutil import public_hostname, repository_name
from autonomedia.site.feed import site_address

from .platforms import DEFAULT_MASTODON_INSTANCE, PLATFORM_META, PLATFORMS

logger = logging.getLogger("autonomedia.settings")

Kind = Literal[
    "bool",
    "int",
    "float",
    "choice",
    "text",
    "timezone",
    "platforms",
    "platform_ints",
    "platform_texts",
    "windows",
    "options",
    "list",
    "lines",
]
#: ``moved``: this copy handed over to another machine. ``other_place``: "live" was
#: switched on elsewhere, so it is a rehearsal here.
Source = Literal["safe_mode", "moved", "other_place", "db", "env", "default"]
#: Where Setup shows a setting: among the everyday ones, on each platform's card,
#: or behind Advanced (M40S3).
Place = Literal["everyday", "platforms", "advanced"]

GROUPS = (
    "General",
    "Publishing",
    "Pacing",
    "Drafts",
    "Questions",
    "Telegram",
    "Research",
    "Engagement",
    "Maintenance",
    "Advanced",
)
TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
FALSE_WORDS = frozenset({"0", "false", "no", "off"})
SAFE_MODE_ENV = "AUTONOMEDIA_SAFE_MODE"
#: Names the machine this copy runs on; unset is a name too (M44S1).
PLACE_ENV = "AUTONOMEDIA_PLACE"
#: Rows of the settings table that are no settings: no page or action shows them.
LIVE_PLACE_KEY = "live_place"
MOVED_KEY = "moved_out"

# Hot-topic sources (plan Phase 7): key -> label. ``research/sources.py`` holds
# the fetchers; a unit test keeps the two in step.
RESEARCH_SOURCES = {
    "google_news": "Google News",
    "google_trends": "Google Trends",
    "hacker_news": "Hacker News",
    "reddit": "Reddit",
    "mastodon": "Mastodon trends",
    "bluesky": "Bluesky trending",
}
# Platforms with an official-API transport (``autonomedia/apis``).
# X, LinkedIn and Facebook Pages go through Buffer's API (apis/buffer).
API_PLATFORMS = {
    "mastodon": "Mastodon",
    "bluesky": "Bluesky",
    "x": "X via Buffer",
    "linkedin": "LinkedIn via Buffer",
    "threads": "Threads",
    "facebook_pages": "Facebook Page via Buffer",
}
#: The dashboard's colour themes (``frontend/static/app.css``), the first by default.
THEMES = {
    "ownwire-black": "ownwire black",
    "monokai-pro-light": "Monokai Pro Light",
    "dracula": "Dracula",
}
#: ``PUBLISH_PLATFORMS=none``: an empty value would mean the default.
NO_PLATFORM = "none"
LIST_MAX_ITEMS = 30
LIST_ITEM_MAX_CHARS = 80
#: ``lines`` kind: one entry per line, for text that holds commas.
LINE_MAX_CHARS = 200
#: ``platform_texts`` kind: the longest text per platform (rewrite notes).
PLATFORM_TEXT_MAX_CHARS = 300

DEFAULT_PLATFORM_CAPS = {
    "x": 3,
    "linkedin": 1,
    "mastodon": 4,
    "bluesky": 6,
    "threads": 3,
    "facebook_pages": 2,
    "farcaster": 3,
    "nostr": 4,
    "lens": 3,
}


@dataclass(frozen=True)
class SettingSpec:
    """One operator setting: key, UI text, kind, default, env name and bounds."""

    key: str
    group: str
    label: str
    help: str
    kind: Kind
    default: Any
    env: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    unit: str = ""
    # ``options`` kind: a label per choice, shown on the Settings page.
    choice_labels: tuple[tuple[str, str], ...] = ()
    # ``text`` kind: an extra check that returns the cleaned value or raises
    # ``ValueError`` (for example ``netutil.public_hostname``).
    check: Callable[[str], str] | None = None
    # Only the operator may change it: the publish gates and the auto-approve
    # fences. ``settings.set`` refuses it for the chat and agent origins
    # (audit v3.0 C3); the Settings page and the CLI are the operator's.
    operator_only: bool = False
    # New settings start behind Advanced; at most 12 are everyday ones.
    place: Place = "advanced"


REGISTRY: tuple[SettingSpec, ...] = (
    SettingSpec(
        "theme",
        "General",
        "Theme",
        "The colours of ownwire, on every device you open it on.",
        "choice",
        next(iter(THEMES)),
        choices=tuple(THEMES),
        choice_labels=tuple(THEMES.items()),
        place="everyday",
    ),
    SettingSpec(
        "timezone",
        "General",
        "Timezone",
        "IANA name such as Europe/Istanbul. Posting windows and the rail clock "
        "use it; daylight saving is handled.",
        "timezone",
        "UTC",
        place="everyday",
    ),
    SettingSpec(
        "show_progress",
        "General",
        "Show progress, quests, streak and recap",
        "The Suggestions page's setup strip, quests, streak and weekly recap. "
        "Off hides them; the scorecard stays, because it is a safety record.",
        "bool",
        True,
        env="SHOW_PROGRESS",
    ),
    SettingSpec(
        "declared_breaks",
        "General",
        "Declared breaks",
        "Weeks you are away on purpose, as YYYY-MM-DD..YYYY-MM-DD separated by "
        "commas. A week a break overlaps never breaks the posting streak.",
        "list",
        (),
        env="DECLARED_BREAKS",
    ),
    SettingSpec(
        "site_url",
        "General",
        "Your website",
        "Its https address, such as https://example.com. ownwire reads the public "
        "list of posts there (/blog.json) once a day for Library, Site posts. Only "
        "for your own site: its links are treated as yours. Reset stops it.",
        "text",
        "",
        env="SITE_URL",
        check=site_address,
        operator_only=True,
    ),
    SettingSpec(
        "site_repository",
        "General",
        "Your website's repository",
        "On GitHub, as owner/name. ownwire publishes an article you approved there: "
        "a pull request with one new file, merged once the site's own check passed. "
        "It needs SITE_GITHUB_TOKEN in .env, a token for this repository only.",
        "text",
        "",
        env="SITE_REPOSITORY",
        check=repository_name,
        operator_only=True,
    ),
    SettingSpec(
        "scheduler_mode",
        "Publishing",
        "Scheduler mode",
        "Off does nothing. Rehearsal (dry) shows what would be posted. "
        "Live posts, when publishing is enabled.",
        "choice",
        "off",
        env="SCHEDULER_MODE",
        choices=("off", "dry", "live"),
        operator_only=True,
        place="everyday",
    ),
    SettingSpec(
        "publish_enabled",
        "Publishing",
        "Publishing enabled",
        "Off: nothing is posted, whatever the mode. "
        "While safe mode is on (AUTONOMEDIA_SAFE_MODE=1) it cannot be switched on.",
        "bool",
        False,
        env="PUBLISH_ENABLED",
        operator_only=True,
        place="everyday",
    ),
    SettingSpec(
        "publishable_platforms",
        "Publishing",
        "Platforms allowed to publish",
        "Enable a platform only after one supervised real post. A platform that is "
        "off never posts, raises no alerts and gets no reserve rewrites. The same "
        "switch is on each Platforms card.",
        "platforms",
        frozenset({"mastodon"}),
        env="PUBLISH_PLATFORMS",
        operator_only=True,
        place="platforms",
    ),
    SettingSpec(
        "api_platforms",
        "Publishing",
        "Post through the official API",
        "These platforms post, check their sign-in and read engagement through "
        "their official API instead of the browser. The credentials stay in .env: "
        "MASTODON_ACCESS_TOKEN for Mastodon; BLUESKY_HANDLE and "
        "BLUESKY_APP_PASSWORD for Bluesky; THREADS_ACCESS_TOKEN for Threads; "
        "NEYNAR_API_KEY and NEYNAR_SIGNER_UUID for Farcaster and NOSTR_SECRET_KEY "
        "for Nostr, and `autonomedia-ideas lens-login` for Lens (these three "
        "always on their API); "
        "BUFFER_API_KEY for the platforms "
        "posted via Buffer (connect each one in Buffer first).",
        "options",
        frozenset(),
        choices=tuple(API_PLATFORMS),
        choice_labels=tuple(API_PLATFORMS.items()),
        place="platforms",
    ),
    SettingSpec(
        "publish_min_interval_seconds",
        "Publishing",
        "Retry cool-down per platform",
        "Shortest time between two publish attempts on one platform.",
        "float",
        30.0,
        env="PUBLISH_MIN_INTERVAL_SECONDS",
        minimum=0,
        unit="seconds",
    ),
    SettingSpec(
        "session_max_age_hours",
        "Publishing",
        "Session check interval",
        "A platform login counts as verified for this long after a connect or a "
        "successful check. The app re-checks at half this age; a publish checks "
        "first unless the platform was verified in the last hour.",
        "int",
        24,
        env="AUTONOMEDIA_SESSION_MAX_AGE_HOURS",
        minimum=2,
        maximum=168,
        unit="hours",
    ),
    SettingSpec(
        "sched_platform_caps",
        "Pacing",
        "Daily cap per platform",
        "Most posts one platform receives per day.",
        "platform_ints",
        DEFAULT_PLATFORM_CAPS,
        env="SCHED_PLATFORM_CAPS",
        minimum=0,
        maximum=100,
        unit="posts/day",
        place="platforms",
    ),
    SettingSpec(
        "sched_min_gap_minutes",
        "Pacing",
        "Gap on one platform",
        "Minimum time between two posts on the same platform.",
        "float",
        90.0,
        env="SCHED_MIN_GAP_MINUTES",
        minimum=0,
        unit="minutes",
        place="everyday",
    ),
    SettingSpec(
        "sched_global_gap_minutes",
        "Pacing",
        "Gap across platforms",
        "Minimum time between any two posts.",
        "float",
        15.0,
        env="SCHED_GLOBAL_GAP_MINUTES",
        minimum=0,
        unit="minutes",
        place="everyday",
    ),
    SettingSpec(
        "sched_link_window_hours",
        "Pacing",
        "Same-link window",
        "After a link goes out, how long the same link waits.",
        "float",
        72.0,
        env="SCHED_LINK_WINDOW_HOURS",
        minimum=0,
        unit="hours",
        place="everyday",
    ),
    SettingSpec(
        "sched_link_window_scope",
        "Pacing",
        "Same-link scope",
        "global: any platform claims the link. idea: the same idea. "
        "platform: the same platform.",
        "choice",
        "global",
        env="SCHED_LINK_WINDOW_SCOPE",
        choices=("global", "idea", "platform"),
    ),
    SettingSpec(
        "posting_windows",
        "Pacing",
        "Posting windows",
        "Local times (in the timezone above) when the scheduler may publish, "
        "HH:MM-HH:MM separated by commas; a window may cross midnight. Missed "
        "windows are skipped, never made up. 'any' means any time.",
        "windows",
        "09:00-11:00, 13:00-14:00, 18:00-20:00, 23:00-01:00",
        env="POSTING_WINDOWS",
        place="everyday",
    ),
    SettingSpec(
        "sched_spread_minutes",
        "Pacing",
        "Irregular times",
        "Posts do not go out on the dot: each platform starts up to this long "
        "after a window opens, and the pauses between posts vary too. 0 turns "
        "it off. A post with a set time keeps its time, and a platform with "
        "many posts a day starts when the window opens.",
        "float",
        40.0,
        env="SCHED_SPREAD_MINUTES",
        minimum=0,
        maximum=240,
        unit="minutes",
    ),
    SettingSpec(
        "sched_max_interval_days",
        "Pacing",
        "Longest repeat interval",
        "Upper bound for any idea's repeat interval.",
        "float",
        112.0,
        env="SCHED_MAX_INTERVAL_DAYS",
        minimum=1,
        unit="days",
    ),
    SettingSpec(
        "recurring_max_gap_days",
        "Pacing",
        "Recurring ideas: longest gap",
        "A recurring idea must appear on every platform it targets at least "
        "this often, unless the idea sets its own gap.",
        "float",
        30.0,
        minimum=1,
        maximum=365,
        unit="days",
        place="everyday",
    ),
    SettingSpec(
        "llm_enabled",
        "Drafts",
        "AI writing",
        "The model writes drafts and refreshed texts. Off: a draft is your own "
        "text, unchanged, and nothing is sent to a model.",
        "bool",
        True,
        env="AUTONOMEDIA_LLM",
        place="everyday",
    ),
    SettingSpec(
        "freellmapi_model",
        "Drafts",
        "Model",
        "Model name passed to the gateway; auto lets it choose.",
        "text",
        "auto",
        env="FREELLMAPI_MODEL",
    ),
    SettingSpec(
        "blossom_server",
        "Publishing",
        "Image host (Blossom)",
        "Public server that hosts images for Nostr, Farcaster, Threads and "
        "Buffer posts; "
        "uploads are signed with your Nostr key and anyone with the link can "
        "see them.",
        "text",
        "https://blossom.primal.net",
        env="BLOSSOM_SERVER",
    ),
    SettingSpec(
        "freellmapi_vision_model",
        "Drafts",
        "Alt-text model",
        "A vision model at the gateway that drafts alt text for images; "
        "empty means you write alt text yourself.",
        "text",
        "",
        env="FREELLMAPI_VISION_MODEL",
    ),
    SettingSpec(
        "freellmapi_reasoning_effort",
        "Drafts",
        "Reasoning effort",
        "Passed to the gateway with every rewrite.",
        "text",
        "low",
        env="FREELLMAPI_REASONING_EFFORT",
    ),
    SettingSpec(
        "refresh_lead_days",
        "Drafts",
        "Refresh before a return",
        "Days before a recurring idea returns that one refreshed text is written "
        "for review, next to the text that went out. 0 stops it.",
        "int",
        4,
        minimum=0,
        maximum=14,
        unit="days",
        place="everyday",
    ),
    SettingSpec(
        "variant_reserve",
        "Drafts",
        "Rewrite reserve",
        "Extra unpublished drafts kept ready per recurring idea and platform. "
        "0 (recommended): the refresh writes one text when it is needed.",
        "int",
        0,
        minimum=0,
        maximum=5,
        unit="variants",
    ),
    SettingSpec(
        "similarity_threshold",
        "Drafts",
        "Variant similarity limit",
        "A reserve rewrite whose wording is this close (0 to 1, difflib) to an "
        "earlier variant of the same idea and platform is rejected and rewritten.",
        "float",
        0.85,
        minimum=0.5,
        maximum=1.0,
    ),
    SettingSpec(
        "rewrite_per_hour",
        "Drafts",
        "Rewrites per hour",
        "Most reserve rewrites the job asks the model for in one hour.",
        "int",
        12,
        minimum=1,
        maximum=120,
        unit="rewrites",
    ),
    SettingSpec(
        "rewrite_hints",
        "Drafts",
        "Rewrite notes per platform",
        "Short notes the model reads when it rewrites for a platform, for example "
        "'Write about 150 characters. Use no hashtags.' Suggestion cards propose "
        "them from your own posts. Template drafts (AI off) ignore them.",
        "platform_texts",
        {},
        env="REWRITE_HINTS",
        place="platforms",
    ),
    SettingSpec(
        "confidence_familiar_reviewed",
        "Drafts",
        "Familiar: reviews",
        "Reviewed drafts a scope (origin × platform × idea kind) needs before "
        "review sorts its passing drafts first.",
        "int",
        15,
        env="CONFIDENCE_FAMILIAR_REVIEWED",
        minimum=1,
        maximum=1000,
        unit="drafts",
        operator_only=True,
    ),
    SettingSpec(
        "confidence_familiar_unchanged_pct",
        "Drafts",
        "Familiar: approved unchanged",
        "Share of a scope's reviewed drafts approved without an edit, for Familiar.",
        "int",
        80,
        env="CONFIDENCE_FAMILIAR_UNCHANGED_PCT",
        minimum=1,
        maximum=100,
        unit="%",
        operator_only=True,
    ),
    SettingSpec(
        "confidence_trusted_reviewed",
        "Drafts",
        "Trusted: reviews",
        "Reviewed drafts a scope needs before 'approve all passing' for the scope.",
        "int",
        30,
        env="CONFIDENCE_TRUSTED_REVIEWED",
        minimum=1,
        maximum=1000,
        unit="drafts",
        operator_only=True,
    ),
    SettingSpec(
        "confidence_trusted_days",
        "Drafts",
        "Trusted: days",
        "Days a scope's reviews must span for Trusted.",
        "int",
        14,
        env="CONFIDENCE_TRUSTED_DAYS",
        minimum=1,
        maximum=365,
        unit="days",
        operator_only=True,
    ),
    SettingSpec(
        "confidence_trusted_unchanged_pct",
        "Drafts",
        "Trusted: approved unchanged",
        "Share approved without an edit, for Trusted.",
        "int",
        90,
        env="CONFIDENCE_TRUSTED_UNCHANGED_PCT",
        minimum=1,
        maximum=100,
        unit="%",
        operator_only=True,
    ),
    SettingSpec(
        "confidence_trusted_recent",
        "Drafts",
        "Trusted: recent reviews",
        "The last reviews of a scope that must hold no rejection, for Trusted.",
        "int",
        10,
        env="CONFIDENCE_TRUSTED_RECENT",
        minimum=1,
        maximum=100,
        unit="reviews",
        operator_only=True,
    ),
    SettingSpec(
        "confidence_delegated_days",
        "Drafts",
        "Delegated: days at Trusted",
        "Days a scope must stay Trusted, with no needs_review, halt o"
        "r drop in engagement, before auto-approve is offered.",
        "int",
        14,
        env="CONFIDENCE_DELEGATED_DAYS",
        minimum=1,
        maximum=365,
        unit="days",
        operator_only=True,
    ),
    SettingSpec(
        "confidence_daily_cap",
        "Drafts",
        "Delegated: daily cap",
        "Most drafts auto-approved per scope in 24 hours.",
        "int",
        3,
        env="CONFIDENCE_DAILY_CAP",
        minimum=1,
        maximum=50,
        unit="drafts",
        operator_only=True,
    ),
    SettingSpec(
        "confidence_veto_hours",
        "Drafts",
        "Delegated: veto window",
        "Hours an auto-approved draft waits before the scheduler may "
        "post it; reject it in that time to veto.",
        "int",
        6,
        env="CONFIDENCE_VETO_HOURS",
        minimum=1,
        maximum=168,
        unit="hours",
        operator_only=True,
    ),
    SettingSpec(
        "brand_stale_days",
        "Drafts",
        "Brand check age",
        "A brand handle checked longer ago than this shows as stale.",
        "int",
        90,
        env="BRAND_STALE_DAYS",
        minimum=0,
        unit="days",
    ),
    SettingSpec(
        "compose_hold_seconds",
        "Drafts",
        "Composer hold",
        "How long a composer check keeps the typed draft on screen.",
        "float",
        5.0,
        env="COMPOSE_HOLD_SECONDS",
        minimum=0,
        maximum=600,
        unit="seconds",
    ),
    SettingSpec(
        "questions_enabled",
        "Questions",
        "Ask me one question a day",
        "A question on Today whose answer becomes a private note. Off: none is "
        "asked or shown.",
        "bool",
        True,
    ),
    SettingSpec(
        "question_hour",
        "Questions",
        "Ask from",
        "Hour of the day, in the timezone above, from which the question shows: "
        "17 is 5 in the afternoon.",
        "int",
        17,
        minimum=0,
        maximum=23,
        unit="hour, 0 to 23",
    ),
    SettingSpec(
        "question_language",
        "Questions",
        "Language of the questions",
        "en or tr. A question about one of your notes follows the note's language.",
        "choice",
        "en",
        choices=("en", "tr"),
    ),
    SettingSpec(
        "question_opinions",
        "Questions",
        "Your own questions",
        "One per line. Asked when no note or campaign gives a better one. Empty: "
        "ownwire's own list.",
        "lines",
        (),
    ),
    SettingSpec(
        "telegram_questions",
        "Telegram",
        "Ask the daily question in Telegram",
        "The question also comes to your bot, and your reply is the answer. It may "
        "quote your own note or post, never other people's words.",
        "bool",
        True,
    ),
    SettingSpec(
        "telegram_alerts",
        "Telegram",
        "Send alerts to Telegram",
        "A message when something needs you: a post failed, a platform signed out, "
        "posting stopped.",
        "bool",
        True,
    ),
    SettingSpec(
        "telegram_approvals",
        "Telegram",
        "Approve texts in Telegram",
        "Your bot shows you one waiting text at a time, with Approve, Drop and Later. "
        "Whoever can use your Telegram can then approve posts, so switch on its "
        "two-step verification first.",
        "bool",
        False,
        operator_only=True,
    ),
    SettingSpec(
        "research_sources",
        "Research",
        "Hot-topic sources",
        "Sources a research run reads. Each is a free public feed; nothing signs "
        "in and nothing is posted. A failing source marks the run partial.",
        "options",
        frozenset(RESEARCH_SOURCES),
        choices=tuple(RESEARCH_SOURCES),
        choice_labels=tuple(RESEARCH_SOURCES.items()),
    ),
    SettingSpec(
        "research_terms",
        "Research",
        "Watch terms",
        "Comma-separated words or phrases searched on Google News, together with "
        "the display names of the brands in the ledger. Empty: brands only.",
        "list",
        (),
        place="everyday",
    ),
    SettingSpec(
        "research_subreddits",
        "Research",
        "Subreddits",
        "Comma-separated subreddit names (without r/) whose top posts of the day "
        "are read. Empty: Reddit is skipped.",
        "list",
        (),
    ),
    SettingSpec(
        "research_region",
        "Research",
        "Region",
        "Two-letter country code for Google News and Google Trends, such as US, "
        "GB or TR.",
        "text",
        "US",
    ),
    SettingSpec(
        "research_language",
        "Research",
        "Language",
        "Language code for Google News results, such as en or tr.",
        "text",
        "en",
    ),
    SettingSpec(
        "research_mastodon_instance",
        "Research",
        "Mastodon instance",
        "Host whose public trends are read, such as mastodon.social. No sign-in. "
        "A bare public host name: no port, path, or private address.",
        "text",
        DEFAULT_MASTODON_INSTANCE,
        check=public_hostname,
    ),
    SettingSpec(
        "research_items_per_source",
        "Research",
        "Items per source",
        "Most items kept from each source in one run, best ranked first.",
        "int",
        30,
        minimum=5,
        maximum=100,
        unit="items",
    ),
    SettingSpec(
        "engagement_interval_minutes",
        "Engagement",
        "Check replies and numbers every",
        "Likes, reposts and replies of every connected platform. Buffer's free "
        "plan allows 600 requests a day; one check uses about five per channel. "
        "0 stops it (Check now still works).",
        "int",
        120,
        minimum=0,
        maximum=1440,
        unit="minutes",
        place="everyday",
    ),
    SettingSpec(
        "engagement_window_days",
        "Engagement",
        "Engagement window",
        "Posts published within this many days have their numbers refreshed; "
        "older posts keep their last reading.",
        "int",
        14,
        minimum=1,
        maximum=90,
        unit="days",
    ),
    SettingSpec(
        "backups_keep",
        "Maintenance",
        "Backups to keep",
        "Newest database backups kept in runtime/backups; older ones are "
        "deleted after each new backup.",
        "int",
        14,
        env="AUTONOMEDIA_BACKUPS_KEEP",
        minimum=1,
        maximum=365,
        unit="backups",
    ),
    SettingSpec(
        "events_days",
        "Maintenance",
        "Keep events for",
        "Older events are written to storage/archive/events (gzip JSON lines, one "
        "file per month) and then removed from the database.",
        "int",
        365,
        env="AUTONOMEDIA_EVENTS_DAYS",
        minimum=30,
        maximum=3650,
        unit="days",
    ),
    SettingSpec(
        "screenshots_days",
        "Maintenance",
        "Keep screenshots for",
        "Older screenshots are deleted, except the evidence of a published post, "
        "which is kept as its proof.",
        "int",
        90,
        env="AUTONOMEDIA_SCREENSHOTS_DAYS",
        minimum=7,
        maximum=3650,
        unit="days",
    ),
    SettingSpec(
        "sched_tick_seconds",
        "Advanced",
        "Scheduler tick",
        "How often the scheduler loop wakes up.",
        "float",
        60.0,
        env="SCHED_TICK_SECONDS",
        minimum=1,
        maximum=3600,
        unit="seconds",
    ),
    SettingSpec(
        "sched_soft_pool",
        "Advanced",
        "Soft pool size",
        "Approved contents per platform below which the queue warns.",
        "int",
        10,
        env="SCHED_SOFT_POOL",
        minimum=1,
        unit="contents",
    ),
)

SPECS: dict[str, SettingSpec] = {spec.key: spec for spec in REGISTRY}


class SettingsError(ValueError):
    """Validation failed; ``errors`` maps each refused key to its reason."""

    def __init__(self, errors: Mapping[str, str]) -> None:
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = dict(errors)


# --- coercion -----------------------------------------------------------------
def _bounded(spec: SettingSpec, number: float) -> None:
    if spec.minimum is not None and number < spec.minimum:
        raise ValueError(f"must be at least {spec.minimum:g}")
    if spec.maximum is not None and number > spec.maximum:
        raise ValueError(f"must be at most {spec.maximum:g}")


def _number(spec: SettingSpec, raw: Any, integer: bool) -> int | float:
    if isinstance(raw, bool):
        raise ValueError("must be a number")
    if isinstance(raw, str):
        raw = raw.strip()
        try:
            raw = int(raw) if integer else float(raw)
        except ValueError:
            raise ValueError("must be a number") from None
    if integer and isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    if integer and not isinstance(raw, int):
        raise ValueError("must be a whole number")
    if not isinstance(raw, int | float):
        raise ValueError("must be a number")
    _bounded(spec, raw)
    return int(raw) if integer else float(raw)


def _platform_set(raw: Any) -> frozenset[str]:
    items = raw.split(",") if isinstance(raw, str) else raw
    if not isinstance(items, list | tuple | set | frozenset):
        raise ValueError("must be a list of platforms")
    names = frozenset(str(item).strip().lower() for item in items if str(item).strip())
    unknown = sorted(names - set(PLATFORMS))
    if unknown:
        raise ValueError(f"unknown platform: {', '.join(unknown)}")
    return names


def _platform_ints(spec: SettingSpec, raw: Any) -> dict[str, int]:
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raise ValueError("must map platforms to numbers")
    unknown = sorted(set(raw) - set(PLATFORMS))
    if unknown:
        raise ValueError(f"unknown platform: {', '.join(unknown)}")
    merged = {name: int(spec.default.get(name, 0)) for name in PLATFORMS}
    for name, value in raw.items():
        try:
            merged[name] = int(_number(spec, value, integer=True))
        except ValueError as exc:
            raise ValueError(f"{name} {exc}") from None
    return merged


def _platform_texts(raw: Any) -> dict[str, str]:
    """Platform → short text (M29S3 ``rewrite_hints``); empty texts are dropped."""
    if isinstance(raw, str):
        raw = json.loads(raw) if raw.strip() else {}
    if not isinstance(raw, dict):
        raise ValueError("must map platforms to text")
    unknown = sorted(set(raw) - set(PLATFORMS))
    if unknown:
        raise ValueError(f"unknown platform: {', '.join(unknown)}")
    texts: dict[str, str] = {}
    for name in PLATFORMS:
        text = " ".join(str(raw.get(name) or "").split())
        if len(text) > PLATFORM_TEXT_MAX_CHARS:
            raise ValueError(f"{name}: at most {PLATFORM_TEXT_MAX_CHARS} characters")
        if text:
            texts[name] = text
    return texts


def coerce(spec: SettingSpec, raw: Any) -> Any:
    """Validate one value from the API, CLI or database; raise ``ValueError``."""
    if spec.kind == "bool":
        if isinstance(raw, bool):
            return raw
        word = str(raw).strip().lower()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
        raise ValueError("must be true or false")
    if spec.kind in ("int", "float"):
        return _number(spec, raw, integer=spec.kind == "int")
    if spec.kind == "choice":
        word = str(raw).strip().lower()
        if word not in spec.choices:
            raise ValueError(f"must be one of: {', '.join(spec.choices)}")
        return word
    if spec.kind == "text":
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("must be non-empty text")
        return spec.check(raw.strip()) if spec.check else raw.strip()
    if spec.kind == "timezone":
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("must be an IANA timezone name such as Europe/Istanbul")
        try:
            ZoneInfo(raw.strip())
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(
                f"'{raw}' is not an IANA timezone name (for example Europe/Istanbul)"
            ) from None
        return raw.strip()
    if spec.kind == "windows":
        if not isinstance(raw, str):
            raise ValueError("must be text like 09:00-11:00, 18:00-20:00")
        from autonomedia.core import windows  # local: windows is import-light

        return windows.canonical(raw)
    if spec.kind == "platforms":
        return _platform_set(raw)
    if spec.kind == "platform_ints":
        return _platform_ints(spec, raw)
    if spec.kind == "platform_texts":
        return _platform_texts(raw)
    if spec.kind == "options":
        return _option_set(spec, raw)
    if spec.kind == "list":
        return _word_list(raw)
    if spec.kind == "lines":
        return _line_list(raw)
    raise ValueError(f"unsupported kind {spec.kind}")


def _option_set(spec: SettingSpec, raw: Any) -> frozenset[str]:
    items = raw.split(",") if isinstance(raw, str) else raw
    if not isinstance(items, list | tuple | set | frozenset):
        raise ValueError("must be a list of names")
    names = frozenset(str(item).strip().lower() for item in items if str(item).strip())
    unknown = sorted(names - set(spec.choices))
    if unknown:
        raise ValueError(
            f"unknown: {', '.join(unknown)}; expected any of {', '.join(spec.choices)}"
        )
    return names


def _word_list(raw: Any) -> tuple[str, ...]:
    """Comma-separated text or a list, trimmed and de-duplicated; may be empty."""
    items = raw.split(",") if isinstance(raw, str) else raw
    if not isinstance(items, list | tuple):
        raise ValueError("must be comma-separated text or a list")
    return _entries(items, LIST_ITEM_MAX_CHARS)


def _line_list(raw: Any) -> tuple[str, ...]:
    """Text with one entry per line, or a list; cleaned like a word list."""
    items = raw.splitlines() if isinstance(raw, str) else raw
    if not isinstance(items, list | tuple):
        raise ValueError("must be text with one entry per line, or a list")
    return _entries(items, LINE_MAX_CHARS)


def _entries(items: list[Any] | tuple[Any, ...], max_chars: int) -> tuple[str, ...]:
    words: list[str] = []
    for item in items:
        word = " ".join(str(item).split())
        if not word:
            continue
        if len(word) > max_chars:
            raise ValueError(f"'{word[:20]}…' is over {max_chars} characters")
        if word.casefold() not in {w.casefold() for w in words}:
            words.append(word)
    if len(words) > LIST_MAX_ITEMS:
        raise ValueError(f"at most {LIST_MAX_ITEMS} entries")
    return tuple(words)


def to_json(spec: SettingSpec, value: Any) -> Any:
    """A JSON-safe form of a resolved value (sets become sorted lists)."""
    if spec.kind in ("platforms", "options"):
        return sorted(value)
    if spec.kind in ("list", "lines"):
        return list(value)
    return value


def _from_env(spec: SettingSpec, text: str) -> Any:
    """Parse an environment value as leniently as the old env-only reader."""
    if spec.kind == "bool":
        word = text.strip().lower()
        # Preserve the historic reading: an unknown word means "not the
        # non-default", so a typo never flips a switch.
        return word in TRUE_WORDS if spec.default is False else word not in FALSE_WORDS
    if spec.kind in ("int", "float"):
        number = float(text.strip())
        if spec.minimum is not None:
            number = max(spec.minimum, number)
        if spec.maximum is not None:
            number = min(spec.maximum, number)
        return int(number) if spec.kind == "int" else number
    if spec.kind == "platforms":
        # Historic reading: any comma-separated names, unknown ones included.
        names = frozenset(p.strip().lower() for p in text.split(",") if p.strip())
        return names - {NO_PLATFORM}
    if spec.kind == "platform_ints":
        parsed = json.loads(text)
        merged = dict(spec.default)
        merged.update(
            {
                str(k): int(v)
                for k, v in parsed.items()
                if isinstance(v, int | float) and not isinstance(v, bool)
            }
        )
        return merged
    return coerce(spec, text)


# --- resolution ---------------------------------------------------------------
def safe_mode() -> bool:
    """True when ``AUTONOMEDIA_SAFE_MODE`` is a true word (1, true, yes, on)."""
    return os.getenv(SAFE_MODE_ENV, "").strip().lower() in TRUE_WORDS


def place() -> str:
    """The name of this machine, from ``AUTONOMEDIA_PLACE``; empty when unset."""
    return os.getenv(PLACE_ENV, "").strip()


def moved() -> bool:
    """True once ``move-out`` handed this database over to another machine."""
    from autonomedia.core import database

    return database.read_setting(MOVED_KEY) is not None


def set_moved(on: bool) -> None:
    """Mark this copy as handed over, or take the mark back."""
    from autonomedia.core import database

    if on:
        database.write_settings({MOVED_KEY: json.dumps(place())})
    elif moved():
        database.delete_setting(MOVED_KEY)


def _live_elsewhere() -> bool:
    """Whether "live" was switched on at another machine than this one."""
    from autonomedia.core import database

    saved = database.read_setting(LIVE_PLACE_KEY)
    return (json.loads(saved) if saved is not None else "") != place()


def _lock(spec: SettingSpec) -> Source | None:
    """What holds the setting at off, or ``None``."""
    if spec.key != "publish_enabled":
        return None
    if safe_mode():
        return "safe_mode"
    return "moved" if moved() else None


def _locked(spec: SettingSpec) -> bool:
    return _lock(spec) is not None


def fallback(key: str) -> tuple[Any, Source]:
    """The value without any saved override: environment, else the default."""
    spec = SPECS[key]
    raw = os.getenv(spec.env) if spec.env else None
    if raw is not None and raw.strip():
        try:
            return _from_env(spec, raw), "env"
        except (ValueError, TypeError, json.JSONDecodeError):
            logger.warning(
                "ignoring invalid environment value",
                extra={"setting": key, "env": spec.env},
            )
    default = spec.default
    return (dict(default) if isinstance(default, dict) else default), "default"


# One read per setting inside ``snapshot()``: a view that consults settings
# per row (the scheduler's) reads each once. A ContextVar keeps concurrent
# requests apart.
_SNAPSHOT: ContextVar[dict[str, tuple[Any, Source]] | None] = ContextVar(
    "settings_snapshot", default=None
)


@contextmanager
def snapshot() -> Iterator[None]:
    """Hold every setting read inside the block to its first value."""
    if _SNAPSHOT.get() is not None:
        yield  # already inside one: the outer snapshot rules
        return
    token = _SNAPSHOT.set({})
    try:
        yield
    finally:
        _SNAPSHOT.reset(token)


def resolve(key: str) -> tuple[Any, Source]:
    """The effective value of one setting and where it came from."""
    memo = _SNAPSHOT.get()
    if memo is not None:
        if key not in memo:
            memo[key] = _resolve(key)
        return memo[key]
    return _resolve(key)


def _resolve(key: str) -> tuple[Any, Source]:
    from autonomedia.core import database  # local: database imports config

    spec = SPECS[key]
    if lock := _lock(spec):
        return False, lock
    saved = database.read_setting(key)
    if saved is not None:
        try:
            value = coerce(spec, json.loads(saved))
            # A copied database must never post by itself on a new machine.
            if key == "scheduler_mode" and value == "live" and _live_elsewhere():
                return "dry", "other_place"
            return value, "db"
        except (ValueError, TypeError):
            logger.warning("ignoring invalid saved setting", extra={"setting": key})
    return fallback(key)


def get(key: str) -> Any:
    """The effective value of one setting (see ``resolve``).

    Raises:
        KeyError: If ``key`` is not a registered setting.
    """
    return resolve(key)[0]


def validate(values: Mapping[str, Any]) -> dict[str, Any]:
    """Coerce every value or raise one ``SettingsError`` naming all failures."""
    clean: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for key, raw in values.items():
        spec = SPECS.get(key)
        if spec is None:
            errors[key] = "unknown setting"
        elif lock := _lock(spec):
            errors[key] = (
                f"locked by {SAFE_MODE_ENV}"
                if lock == "safe_mode"
                else "locked: this copy of ownwire has moved to another machine"
            )
        else:
            try:
                clean[key] = coerce(spec, raw)
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                errors[key] = str(exc)
    if not errors:
        errors.update(_retention_covers_delegation(clean))
    if errors:
        raise SettingsError(errors)
    return clean


def _retention_covers_delegation(clean: Mapping[str, Any]) -> dict[str, str]:
    """``events_days`` must cover ``confidence_delegated_days`` (audit v3.0 D6).

    The Delegated offer reads halt events over that many days; retention
    archives older ones, so a shorter window would hide an old halt.
    """
    keys = ("events_days", "confidence_delegated_days")
    if not any(key in clean for key in keys):
        return {}
    events_days, delegated_days = (
        int(clean[key]) if key in clean else int(get(key)) for key in keys
    )
    if events_days >= delegated_days:
        return {}
    message = (
        f"events_days ({events_days}) must be at least "
        f"confidence_delegated_days ({delegated_days})"
    )
    return {key: message for key in keys if key in clean}


def save(values: Mapping[str, Any]) -> dict[str, Any]:
    """Validate all, then persist all in one transaction (all or nothing)."""
    from autonomedia.core import database

    clean = validate(values)
    if not clean:
        return clean
    before = {key: get(key) for key in clean}
    changes = [
        {
            "setting": key,
            "old": to_json(SPECS[key], before[key]),
            "new": to_json(SPECS[key], value),
        }
        for key, value in clean.items()
    ]
    rows = {key: json.dumps(to_json(SPECS[key], value)) for key, value in clean.items()}
    if "scheduler_mode" in clean:
        rows[LIVE_PLACE_KEY] = json.dumps(place())
    database.write_settings(rows, changes=changes)
    for change in changes:
        logger.info("setting changed", extra=change)
    return clean


_switch_lock = threading.Lock()


def switch_platform(platform: str, on: bool) -> None:
    """Add ``platform`` to ``publishable_platforms`` or take it out.

    One switch at a time: two cards switched together must not lose one.
    """
    with _switch_lock:
        current = frozenset(get("publishable_platforms"))
        wanted = current | {platform} if on else current - {platform}
        if wanted != current:
            save({"publishable_platforms": sorted(wanted)})


def set_platform(
    platform: str,
    *,
    daily_limit: int | None = None,
    through: Literal["api", "browser"] | None = None,
    notes: str | None = None,
) -> None:
    """Change one platform's part of the per-platform settings (M40S3).

    ``None`` leaves a part as it is. The stored values are maps of all
    platforms, so the lock keeps two cards from overwriting each other.

    Raises:
        SettingsError: a refused value; nothing is saved.
    """
    with _switch_lock:
        values: dict[str, Any] = {}
        if daily_limit is not None:
            caps = get("sched_platform_caps")
            values["sched_platform_caps"] = {**caps, platform: daily_limit}
        if through is not None:
            if platform not in API_PLATFORMS:
                raise SettingsError({"through": "this platform has one way to post"})
            current = frozenset(get("api_platforms"))
            wanted = current | {platform} if through == "api" else current - {platform}
            values["api_platforms"] = sorted(wanted)
        if notes is not None:
            values["rewrite_hints"] = {**get("rewrite_hints"), platform: notes}
        save(values)


def platform_settings(platform: str) -> dict[str, Any]:
    """One platform's part of the per-platform settings, for its card.

    ``api_name`` is what its API route is called; ``None`` when there is no
    choice of route.
    """
    label = API_PLATFORMS.get(platform)
    return {
        "daily_limit": int(get("sched_platform_caps").get(platform, 0)),
        "through": "api" if platform in get("api_platforms") else "browser",
        "api_name": (label.partition(" via ")[2] or "official API") if label else None,
        "notes": get("rewrite_hints").get(platform, ""),
    }


def reset(key: str) -> None:
    """Drop the saved value; the environment or default applies again."""
    from autonomedia.core import database

    if key not in SPECS:
        raise KeyError(key)
    database.delete_setting(key)
    logger.info("setting reset", extra={"setting": key})


def describe() -> dict[str, Any]:
    """The ``/api/settings`` payload: every spec with its live value."""
    rows = []
    for spec in REGISTRY:
        value, source = resolve(spec.key)
        if spec.kind in ("platforms", "platform_ints", "platform_texts"):
            options = list(PLATFORMS)
            labels = {name: PLATFORM_META[name].label for name in options}
        elif spec.kind == "choice":
            options, labels = [], dict(spec.choice_labels)
        elif spec.kind == "options":
            options = list(spec.choices)
            labels = dict(spec.choice_labels)
        else:
            options, labels = [], {}
        rows.append(
            {
                "key": spec.key,
                "group": spec.group,
                "place": spec.place,
                "label": spec.label,
                "help": spec.help,
                "kind": spec.kind,
                "env": spec.env,
                "unit": spec.unit,
                "minimum": spec.minimum,
                "maximum": spec.maximum,
                "choices": list(spec.choices),
                "options": options,
                "option_labels": labels,
                "default": to_json(spec, spec.default),
                "value": to_json(spec, value),
                "source": source,
                "locked": _locked(spec),
            }
        )
    return {"safe_mode": safe_mode(), "groups": list(GROUPS), "settings": rows}
