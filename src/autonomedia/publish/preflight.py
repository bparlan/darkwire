"""Every check a publish request must pass before anything is claimed."""

from datetime import UTC, datetime
from typing import Any

from autonomedia.content.checks import publish_blocker
from autonomedia.core import sessions
from autonomedia.core.config import settings
from autonomedia.core.config.platforms import PLATFORM_META
from autonomedia.core.database import (
    get_content,
    get_idea,
    get_post_history,
)
from autonomedia.core.status import (
    PUBLISHED,
)
from autonomedia.media.gate import media_blocker
from autonomedia.publish.errors import (
    PublishConflict,
    PublishDisabled,
    PublishNotFound,
    PublishRateLimited,
)
from autonomedia.scheduler import (
    CAMPAIGN_REASONS,
    KEPT_FREE_REASON,
    NEEDS_REVIEW_REASON,
    PASSED_OVER_REASON,
    PIN_REASON,
    SPENT_REASON,
    START_REASON,
    WINDOW_REASON,
    schedule_view,
)

# Every registered handler has a composer and a publish path. The per-platform
# ``PUBLISH_PLATFORMS`` allowlist still decides which may run; it defaults to
# ``mastodon`` until the operator verifies a real post on another platform.
PUBLISHABLE_PLATFORMS = frozenset(PLATFORM_META)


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


def _ignore_manual_blocks(block: str, *, retry_review: bool = False) -> bool:
    """Halts (global or per platform) and the repeat interval are the loop's.

    An explicit operator publish is the operator's own call over them. A
    draft whose last attempt needs review is let through only for an
    operator's retry (``retry_review``): the post may already be live, so the
    scheduler and the CLI never post it again by themselves (audit A1).
    """
    if block.startswith(NEEDS_REVIEW_REASON):
        return retry_review
    return (
        block.startswith(("halted:", "platform halted:"))
        or block
        in (
            "repeat not due",
            "first post not confirmed",  # a manual publish is how the first one happens
            SPENT_REASON,  # the already-published check below names the CLI override
            PIN_REASON,  # "post now" is newer than the time set earlier (M40S1)
            KEPT_FREE_REASON,
            START_REASON,
            WINDOW_REASON,  # windows pace the loop; an operator posts when they choose
            *CAMPAIGN_REASONS.values(),  # turns pace the loop too (M38)
        )
        or block.startswith(PASSED_OVER_REASON)
    )  # the loop's own step-aside


def check_publish_ready(
    content_id: str,
    *,
    repost: bool = False,
    trigger: str = "manual",
    retry_review: bool | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate every manual gate with no side effects.

    Returns the approved content and its idea. The scheduler's halt does not
    stop an explicit operator publish; it only stops the loop.

    A content that already has a published attempt is refused unless
    ``repost`` is set: a repeat is a fresh rewrite (D3), so posting the same
    row twice is a stray click, not a plan. The override is CLI-only
    (``autonomedia-ideas publish --repost``).

    A draft whose latest attempt needs review is refused unless
    ``retry_review`` (default: any trigger but ``"scheduler"``, so the
    dashboard's Retry still works; ``run_publish`` narrows it). A draft the
    schedule view does not list (its idea archived, the draft replaced or
    rejected, or its platform dropped from the idea) is refused (audit A8):
    every pacing gate is read from that row.
    """
    if retry_review is None:
        retry_review = repost or trigger != "scheduler"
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
    if idea.get("archived_at"):
        raise PublishConflict("idea is archived; unarchive it first")
    if content.get("paused_at"):
        raise PublishConflict("content is paused; resume it first")
    veto_until = content.get("veto_until")
    if veto_until and datetime.fromisoformat(str(veto_until)) > datetime.now(UTC):
        # M31S2: an auto-approved draft waits out the operator's veto window.
        raise PublishConflict(
            f"auto-approved; the veto window runs until {veto_until}: "
            "approve it yourself to post it sooner"
        )
    if idea.get("paused_at"):
        raise PublishConflict("idea is paused; resume it first")
    blocker = publish_blocker(content.get("body"), platform)
    if blocker:
        raise PublishConflict(blocker)
    image_hold = media_blocker(content)
    if image_hold:
        raise PublishConflict(image_hold)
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
    if row is None:
        raise PublishConflict(
            "draft is not in the queue: it was replaced by a newer edit, "
            f"rejected, or {platform} is no longer one of its idea's platforms"
        )
    blocks = [
        b
        for b in row["blocks"]
        if not _ignore_manual_blocks(b, retry_review=retry_review or repost)
    ]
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
