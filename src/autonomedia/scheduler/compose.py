"""Compose without submitting: type a stored draft into a composer."""

import asyncio
import json
import logging
from typing import Any

from autonomedia.content.drafts import ensure_draft
from autonomedia.core import sessions
from autonomedia.core.config import settings
from autonomedia.core.database import (
    async_has_compose_attempt,
    async_record_compose,
)
from autonomedia.core.platform.base import ProfileMissing
from autonomedia.platforms.bluesky.task_handler import BlueskyHandler
from autonomedia.platforms.facebook_pages.task_handler import FacebookPagesHandler
from autonomedia.platforms.farcaster.task_handler import FarcasterHandler
from autonomedia.platforms.lens.task_handler import LensHandler
from autonomedia.platforms.linkedin.task_handler import LinkedInHandler
from autonomedia.platforms.mastodon.task_handler import MastodonHandler
from autonomedia.platforms.nostr.task_handler import NostrHandler
from autonomedia.platforms.threads.task_handler import ThreadsHandler
from autonomedia.platforms.x.task_handler import XHandler

#: Pause between platforms when composing one idea everywhere.
COMPOSE_PAUSE_SECONDS = 1

logger = logging.getLogger("autonomedia.scheduler")


HandlerType = (
    type[BlueskyHandler]
    | type[FacebookPagesHandler]
    | type[FarcasterHandler]
    | type[LinkedInHandler]
    | type[MastodonHandler]
    | type[NostrHandler]
    | type[LensHandler]
    | type[ThreadsHandler]
    | type[XHandler]
)


HANDLERS: dict[str, HandlerType] = {
    "mastodon": MastodonHandler,
    "linkedin": LinkedInHandler,
    "x": XHandler,
    "bluesky": BlueskyHandler,
    "threads": ThreadsHandler,
    "facebook_pages": FacebookPagesHandler,
    "farcaster": FarcasterHandler,
    "nostr": NostrHandler,
    "lens": LensHandler,
}


# --- Explicit compose (no submit path) --------------------------------------
def _target_platforms(idea: dict[str, Any]) -> list[str]:
    raw = idea["platforms"]
    return json.loads(raw) if isinstance(raw, str) else list(raw or [])


async def compose_platform(
    idea: dict[str, Any], platform: str, *, require_verified: bool = True
) -> bool:
    """Compose one platform; return True when the composer accepted the draft."""
    idea_id = idea["id"]
    if require_verified:
        verifications = json.loads(idea.get("verification_status") or "{}")
        if not verifications.get(platform, {}).get("verified", False):
            return False
    handler_class = HANDLERS.get(platform)
    if not handler_class:
        logger.error(f"No handler for platform {platform}")
        return False
    state = sessions.session_state(platform)
    if not sessions.usable(state):
        logger.warning(
            f"Idea {idea_id} skipped {platform}: session is {state['status']} "
            f"({state['reason']}); run `autonomedia connect {platform}`"
        )
        return False
    draft = await ensure_draft(idea, platform)
    if await async_has_compose_attempt(idea_id, platform, draft["id"]):
        logger.info(
            f"Idea {idea_id} {platform}: draft {draft['spec_id']} already "
            "composed; nothing submitted"
        )
        return True
    handler = handler_class(str(settings.profile_dir(platform)), task_id=idea_id)
    try:
        result = await handler.compose(draft["body"], options={})
    except ProfileMissing as e:
        logger.warning(f"Idea {idea_id} skipped {platform}: {e}")
        return False
    except Exception as e:
        logger.exception(f"Failed to compose idea {idea_id} for {platform}: {e}")
        await async_record_compose(
            idea_id, platform, success=False, error=str(e), content_id=draft["id"]
        )
        return False
    await async_record_compose(
        idea_id,
        platform,
        success=True,
        content_id=draft["id"],
        observed_text=result.get("observed_text"),
        evidence_path=result.get("evidence_path"),
    )
    if not result.get("text_matches", True):
        logger.warning(
            f"Idea {idea_id} {platform}: composer text differs from the stored "
            f"draft; evidence at {result.get('evidence_path')}"
        )
    logger.info(
        f"Composed idea {idea_id} for {platform} from {draft['spec_id']}; "
        f"evidence {result.get('evidence_path')}"
    )
    return True


async def process_idea(
    idea: dict[str, Any], platforms: list[str] | None = None
) -> None:
    """Compose one idea on each verified platform with a green connection."""
    composed = 0
    for platform in platforms or _target_platforms(idea):
        if await compose_platform(idea, platform, require_verified=platforms is None):
            composed += 1
        await asyncio.sleep(COMPOSE_PAUSE_SECONDS)

    if composed:
        logger.info(
            f"Idea {idea['id']} composed on {composed} platform(s); nothing submitted"
        )
