"""One publish attempt end to end: preflight, claim, API or browser, finish.

The transaction is deliberately boring:

1. ``check_publish_ready`` validates the manual gates with no side effects:
   approval, all three pause scopes, session, platform cap, platform/global
   gap, link window and a short per-content rate limit. The repeat interval is
   the scheduler's gate; a manual publish may run early.
2. ``claim_content_for_publish`` appends the ``attempting`` row atomically.
   The partial unique index allows exactly one in-flight attempt per content.
3. Playwright types the stored body, clicks Publish exactly once, and looks for
   a permalink; a missing permalink triggers the timeline fallback. A platform
   switched to its official API (``autonomedia.apis``) posts with one API call
   instead and reads the post back.
4. ``finish_publish_attempt`` records evidence and the outcome. Repeats append
   published rows; the idea and content stay approved.
"""

import logging
import time
from typing import Any

from autonomedia import apis
from autonomedia.core import sessions
from autonomedia.core.config import settings
from autonomedia.core.database import (
    claim_content_for_publish,
    finish_publish_attempt,
)
from autonomedia.core.platform import get_handler
from autonomedia.core.status import (
    NEEDS_REVIEW,
)
from autonomedia.publish.browser_flow import _publish_one
from autonomedia.publish.errors import PublishError
from autonomedia.publish.preflight import check_publish_ready

logger = logging.getLogger("publish")


async def run_publish(
    content_id: str, trigger: str = "manual", *, repost: bool = False
) -> dict[str, Any]:
    """Run one publish attempt for one content row and return its outcome.

    A published variant is spent (D3): every trigger is refused unless the
    operator forces a repost from the CLI.
    """
    try:
        content, _idea = check_publish_ready(content_id, repost=repost)
    except PublishError as exc:
        logger.warning(f"Publish rejected for {content_id}: {exc}")
        return {
            "outcome": "rejected",
            "content_id": content_id,
            "error": str(exc),
        }

    platform = content["platform"]
    # Check the session before claiming: a refusal here clicks nothing, so it
    # records the session as expired (blocking the queue) without a halt.
    state = await sessions.ensure_live(platform)
    if not sessions.usable(state):
        logger.warning(f"Publish rejected for {content_id}: {state['reason']}")
        return {
            "outcome": "rejected",
            "content_id": content_id,
            "platform": platform,
            "error": f"{state['reason']}; reconnect {platform}",
        }
    attempt_id = claim_content_for_publish(content_id)
    if attempt_id is None:
        logger.warning(f"Publish skipped for {content_id}: claim lost")
        return {
            "outcome": "skipped",
            "content_id": content_id,
            "platform": platform,
            "error": "content is not approved, is paused, or is already in flight",
        }

    profile_dir = str(settings.profile_dir(platform))
    logger.info(
        f"Publishing content {content_id} on {platform} (attempt {attempt_id}, "
        f"trigger={trigger})"
    )
    started = time.monotonic()
    try:
        if apis.uses_api(platform):
            # Official API: the key makes a repeated request a no-op (Mastodon).
            result = await apis.publish(
                platform, content["body"], f"darkwire-{content_id}-{attempt_id}"
            )
        else:
            handler = get_handler(
                platform, profile_dir, task_id=f"publish-{content_id[:8]}"
            )
            result = await _publish_one(
                handler, profile_dir, content_id, content["body"], platform
            )
    except Exception as exc:  # noqa: BLE001 - recorded, not hidden
        logger.exception(f"Publish attempt {attempt_id} crashed")
        result = {
            "status": NEEDS_REVIEW,
            "error": f"{type(exc).__name__}: {exc}",
        }

    duration = time.monotonic() - started
    finish_publish_attempt(
        attempt_id,
        content_id,
        result["status"],
        url=result.get("url"),
        observed_text=result.get("observed_text"),
        evidence_path=result.get("evidence_path"),
        error=result.get("error"),
        external_id=result.get("external_id"),
    )
    logger.info(
        f"Content {content_id} on {platform}: {result['status']} "
        f"in {duration:.1f}s (evidence={result.get('evidence_path')})"
    )
    return {
        "outcome": result["status"],
        "content_id": content_id,
        "platform": platform,
        "attempt_id": attempt_id,
        "duration_seconds": round(duration, 1),
        "url": result.get("url"),
        "observed_text": result.get("observed_text"),
        "evidence_path": result.get("evidence_path"),
        "error": result.get("error"),
    }
