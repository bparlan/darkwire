"""Every check a publish request must pass before anything is claimed."""

from datetime import UTC, datetime
from typing import Any

from autonomedia.content.brands import UNRESOLVED_CLOSE, UNRESOLVED_MARKER
from autonomedia.content.mentions import stray_mentions
from autonomedia.core import sessions
from autonomedia.core.config import settings
from autonomedia.core.database import (
    get_content,
    get_idea,
    get_post_history,
)
from autonomedia.core.status import (
    PUBLISHED,
)
from autonomedia.publish.errors import (
    PublishConflict,
    PublishDisabled,
    PublishNotFound,
    PublishRateLimited,
)
from autonomedia.scheduler import SPENT_REASON, WINDOW_REASON, schedule_view

# Every registered handler has a composer and a publish path. The per-platform
# ``PUBLISH_PLATFORMS`` allowlist still decides which may run; it defaults to
# ``mastodon`` until the operator verifies a real post on another platform.
PUBLISHABLE_PLATFORMS = frozenset(
    {
        "mastodon",
        "linkedin",
        "x",
        "bluesky",
        "threads",
        "facebook_pages",
        "farcaster",
        "nostr",
        "lens",
    }
)


def _age_seconds(stamp: Any) -> float | None:
    """Seconds since a SQLite/ISO timestamp; ``None`` when unparseable."""
    if not stamp:
        return None
    text = str(stamp).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return (datetime.now(UTC) - moment).total_seconds()


def _ignore_manual_blocks(block: str) -> bool:
    """Halts (global or per platform) and the repeat interval are the loop's.

    An explicit operator publish is the operator's own call over them.
    """
    return block.startswith(("halted:", "platform halted:")) or block in (
        "repeat not due",
        "first post not confirmed",  # a manual publish is how the first one happens
        SPENT_REASON,  # the already-published check below names the CLI override
        WINDOW_REASON,  # windows pace the loop; an operator posts when they choose
    )


def check_publish_ready(
    content_id: str, *, repost: bool = False
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate every manual gate with no side effects.

    Returns the approved content and its idea. The scheduler's halt does not
    stop an explicit operator publish; it only stops the loop.

    A content that already has a published attempt is refused unless
    ``repost`` is set: a repeat is a fresh rewrite (D3), so posting the same
    row twice is a stray click, not a plan. The override is CLI-only
    (``autonomedia-ideas publish --repost``).
    """
    if not settings.publish_enabled:
        raise PublishDisabled("publishing is disabled (PUBLISH_ENABLED=false)")
    content = get_content(content_id)
    if content is None:
        raise PublishNotFound(f"content {content_id} not found")
    platform = content["platform"]
    if platform not in PUBLISHABLE_PLATFORMS:
        raise PublishConflict(f"publishing is not implemented for {platform}")
    if platform not in settings.publishable_platforms:
        raise PublishConflict(
            f"{platform} is disabled in PUBLISH_PLATFORMS; "
            "verify one real post before enabling it"
        )
    idea = get_idea(content["idea_id"])
    if idea is None:
        raise PublishNotFound(f"idea {content['idea_id']} not found")
    if not content.get("approved_at"):
        raise PublishConflict("content is not approved; approve it on the rail first")
    if content.get("paused_at"):
        raise PublishConflict("content is paused; resume it first")
    if idea.get("paused_at"):
        raise PublishConflict("idea is paused; resume it first")
    body = content.get("body") or ""
    if not body.strip():
        raise PublishConflict("stored draft is empty")
    if UNRESOLVED_MARKER in body:
        key = body.split(UNRESOLVED_MARKER, 1)[1].split(UNRESOLVED_CLOSE, 1)[0]
        raise PublishConflict(
            f"{platform} draft still contains an unresolved brand token "
            f"{UNRESOLVED_MARKER}{key}{UNRESOLVED_CLOSE}; "
            "fix the handle and re-render"
        )
    strays = stray_mentions(body, platform)
    if strays:
        raise PublishConflict(
            f"{platform} draft tags accounts that are not in the Brand Ledger "
            f"for {platform}: {', '.join(strays)}; redraft it"
        )
    state = sessions.session_state(platform)
    if not sessions.usable(state):
        raise PublishConflict(
            f"session is {state['status']} ({state['reason']}); "
            "connect the platform first"
        )

    view = schedule_view()
    row = next(
        (item for item in view["rows"] if item["content_id"] == content_id), None
    )
    if row is not None:
        blocks = [b for b in row["blocks"] if not _ignore_manual_blocks(b)]
        if blocks:
            reason = blocks[0]
            if "cap" in reason or "gap" in reason:
                raise PublishRateLimited(reason)
            raise PublishConflict(reason)

    history = [
        entry
        for entry in get_post_history(content["idea_id"])
        if entry.get("content_id") == content_id
    ]
    published = [entry for entry in history if entry["status"] == PUBLISHED]
    if published and not repost:
        link = published[0].get("published_url") or "no link recorded"
        raise PublishConflict(
            f"already published on {platform} ({link}); a repeat needs a fresh "
            "rewrite. To post this same text again on purpose, run "
            f"autonomedia-ideas publish --repost {content_id}"
        )
    if published:
        elapsed = _age_seconds(published[0].get("last_posted_at"))
        interval = settings.publish_min_interval_seconds
        if elapsed is not None and elapsed < interval:
            remaining = int(interval - elapsed) + 1
            raise PublishRateLimited(
                f"rate limited; retry in {remaining}s "
                f"(PUBLISH_MIN_INTERVAL_SECONDS={interval:g})"
            )
    return content, idea
