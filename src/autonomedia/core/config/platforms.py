"""The platform roster.

``PLATFORM_META`` holds one record per platform the product talks about: its
label, the URL an operator signs in at, the cookies that prove the login, and
the copy its card shows. Two independent capabilities are declared here:

- ``connectable`` - a session connector exists, so an operator can sign in and
  the platform appears as an operable account in the rail and Platforms page.
- ``available`` - a compose handler exists, so drafts, ``PUT /contents`` and the
  scheduler may target it.

``CONNECTABLE_PLATFORMS`` is derived from ``connectable``; ``PLATFORMS`` - the
capability registry that seeds ``connections``, admits ``PUT /contents`` and
decides what the scheduler may compose on - is derived from ``available``. A
name with neither flag is declared and shown as planned; it is refused by every
write path until its connectors land.
"""

from dataclasses import dataclass

#: The Mastodon host research reads public trends from unless the operator
#: picks another (``research_mastodon_instance``).
DEFAULT_MASTODON_INSTANCE = "mastodon.social"


@dataclass(frozen=True)
class PlatformSpec:
    """Everything the runtime knows about one platform, wired or not."""

    name: str
    label: str
    login_url: str
    session_cookies: tuple[str, ...] | None = None
    available: bool = False
    connectable: bool = False
    blurb: str = ""
    handle_placeholder: str = ""


PLATFORM_META: dict[str, PlatformSpec] = {
    "mastodon": PlatformSpec(
        name="mastodon",
        label="Mastodon",
        login_url="https://mastodon.social",
        session_cookies=("_mastodon_session", "mastodon_session"),
        available=True,
        connectable=True,
        blurb="Conversational and friendly. Up to 500 characters, hashtags welcome.",
        handle_placeholder="@you@mastodon.social",
    ),
    "linkedin": PlatformSpec(
        name="linkedin",
        label="LinkedIn",
        login_url="https://www.linkedin.com",
        session_cookies=("li_at",),
        available=True,
        connectable=True,
        blurb="Professional title plus summary. Up to 3000 characters.",
        handle_placeholder="your-name",
    ),
    "x": PlatformSpec(
        name="x",
        label="X (Twitter)",
        login_url="https://x.com",
        session_cookies=("auth_token",),
        available=True,
        connectable=True,
        blurb="Punchy hook. Up to 280 characters, up to 3 hashtags.",
        handle_placeholder="@yourhandle",
    ),
    "threads": PlatformSpec(
        name="threads",
        label="Threads",
        login_url="https://www.threads.com",
        session_cookies=("sessionid",),
        available=True,
        connectable=True,
        blurb="Short, conversational posts from your Instagram account.",
        handle_placeholder="@yourhandle",
    ),
    "bluesky": PlatformSpec(
        name="bluesky",
        label="Bluesky",
        login_url="https://bsky.app",
        available=True,
        connectable=True,
        blurb="AT Protocol microblog. Up to 300 characters, links welcome.",
        handle_placeholder="@you.bsky.social",
    ),
    "facebook_pages": PlatformSpec(
        name="facebook_pages",
        label="Facebook Pages",
        login_url="https://www.facebook.com",
        session_cookies=("c_user", "xs"),
        available=True,
        connectable=True,
        blurb="Page posts for your business presence.",
        handle_placeholder="your-page",
    ),
    "farcaster": PlatformSpec(
        name="farcaster",
        label="Farcaster",
        login_url="https://farcaster.xyz",
        available=True,
        connectable=True,
        blurb="Open social protocol, posted through Neynar's API. Up to 320 bytes.",
        handle_placeholder="@you",
    ),
    "nostr": PlatformSpec(
        name="nostr",
        label="Nostr",
        login_url="https://njump.me",
        available=True,
        connectable=True,
        blurb="Signed notes sent to public relays; no company in between.",
        handle_placeholder="npub1...",
    ),
    "lens": PlatformSpec(
        name="lens",
        label="Lens",
        login_url="https://hey.xyz",
        available=True,
        connectable=True,
        blurb="Onchain social, posted through the Lens API with signless mode.",
        handle_placeholder="@you",
    ),
}

PLATFORMS: tuple[str, ...] = tuple(
    name for name, spec in PLATFORM_META.items() if spec.available
)

CONNECTABLE_PLATFORMS: tuple[str, ...] = tuple(
    name for name, spec in PLATFORM_META.items() if spec.connectable
)
