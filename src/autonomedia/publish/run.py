"""One publish attempt end to end: preflight, claim, API or browser, finish.

The transaction is deliberately boring:

1. ``check_publish_ready`` validates the manual gates with no side effects:
   approval, all three pause scopes, session, platform cap, platform/global
   gap, link window and a short per-content rate limit. The repeat interval is
   the scheduler's gate; a manual publish may run early.
2. A browser publish takes its profile lock; a scheduler publish re-reads the
   halts and the mode. ``claim_content_for_publish`` then appends the
   ``attempting`` row atomically, refusing an archived idea, a published
   draft (unless reposting) and one whose latest attempt needs review. The
   partial unique index allows exactly one in-flight attempt per content.
3. Playwright types the stored body, clicks Publish exactly once, and looks for
   a permalink; a missing permalink triggers the timeline fallback. A platform
   switched to its official API (``autonomedia.apis``) posts with one API call
   instead and reads the post back.
4. ``finish_publish_attempt`` records evidence and the outcome. Repeats append
   published rows; the idea and content stay approved.
"""

import asyncio
import logging
import time
from typing import Any

from autonomedia import apis
from autonomedia.browser.provider import profile_lock
from autonomedia.core import sessions
from autonomedia.core.config import settings
from autonomedia.core.database import (
    claim_content_for_publish,
    finish_publish_attempt,
    platform_halts,
    runtime_flag,
)
from autonomedia.core.platform import get_handler
from autonomedia.core.status import (
    FAILED,
    NEEDS_REVIEW,
)
from autonomedia.publish.browser_flow import _publish_one
from autonomedia.publish.errors import PublishError
from autonomedia.publish.preflight import check_publish_ready
from autonomedia.scheduler.modes import effective_mode

logger = logging.getLogger("publish")


#: Triggers that may publish a draft whose latest attempt needs review: an
#: operator's own click (Publish now, or Retry with ``confirm=true``), after
#: looking at the platform. The scheduler and the CLI (another process, which
#: may race the app's own attempt) may not, unless ``--repost`` (audit A1, A3).
REVIEW_RETRY_TRIGGERS = frozenset({"manual", "manual-retry"})

#: The trigger the scheduler's tick passes.
SCHEDULER_TRIGGER = "scheduler"

#: How long a publish waits for its browser profile (a connect or session
#: check may hold it) before giving up with nothing claimed (audit A6).
PROFILE_LOCK_TIMEOUT_SECONDS = 60.0


def idempotency_key(content_id: str, attempt_id: int, *, repost: bool) -> str:
    """The API idempotency key: one per draft, so a retry is deduplicated.

    Derived from the content alone (audit A4): an operator retry or a resent
    request carries the same key, so Mastodon's ``Idempotency-Key``, Neynar's
    ``idem`` and the Lens metadata id see a repeat. A deliberate ``--repost``
    of the same text is a new post, so it adds the attempt id.
    """
    if repost:
        return f"darkwire-{content_id}-repost-{attempt_id}"
    return f"darkwire-{content_id}"


def _scheduler_stop_reason(platform: str) -> str | None:
    """A halt or a mode change that arrived while a scheduler publish waited.

    The preflight lets halts through for every trigger, and the session probe
    and the profile lock can take a while; the scheduler reads them again
    just before its claim (audit A7).
    """
    mode = effective_mode()
    if mode != "live":
        return f"scheduler mode changed to {mode}"
    halt = runtime_flag("halt")
    if halt:
        return f"halted: {halt}"
    platform_halt = platform_halts().get(platform)
    if platform_halt:
        return f"platform halted: {platform_halt}"
    return None


async def run_publish(
    content_id: str, trigger: str = "manual", *, repost: bool = False
) -> dict[str, Any]:
    """Run one publish attempt for one content row and return its outcome.

    A published variant is spent (D3): every trigger is refused unless the
    operator forces a repost from the CLI. A draft whose latest attempt needs
    review is refused to the scheduler and the CLI (``REVIEW_RETRY_TRIGGERS``).
    """
    retry_review = repost or trigger in REVIEW_RETRY_TRIGGERS
    try:
        # The preflight, claim and finish read SQLite: worker threads, so the
        # event loop never waits on the database lock (audit v2.0 E1).
        content, _idea = await asyncio.to_thread(
            check_publish_ready,
            content_id,
            repost=repost,
            trigger=trigger,
            retry_review=retry_review,
        )
    except PublishError as exc:
        logger.warning(f"Publish rejected for {content_id}: {exc}")
        return _rejected(content_id, None, str(exc))

    platform = content["platform"]
    # Check the session before claiming: a refusal here clicks nothing, so it
    # records the session as expired (blocking the queue) without a halt.
    state = await sessions.ensure_live(platform)
    if not sessions.usable(state):
        logger.warning(f"Publish rejected for {content_id}: {state['reason']}")
        return _rejected(
            content_id, platform, f"{state['reason']}; reconnect {platform}"
        )

    profile_dir = str(settings.profile_dir(platform))
    if apis.uses_api(platform):
        return await _claim_and_publish(
            content, trigger, profile_dir, repost=repost, retry_review=retry_review
        )
    # A browser publish takes the profile lock before its claim (audit A6):
    # waiting behind a connect or a session check must not age the claimed
    # attempt towards the stale sweep, which would park it mid-publish.
    lock = profile_lock(profile_dir)
    try:
        await asyncio.wait_for(lock.acquire(), PROFILE_LOCK_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.warning(f"Publish skipped for {content_id}: profile busy")
        return {
            "outcome": "skipped",
            "content_id": content_id,
            "platform": platform,
            "error": (
                f"the {platform} browser profile stayed busy for "
                f"{PROFILE_LOCK_TIMEOUT_SECONDS:g}s; nothing was claimed"
            ),
        }
    try:
        return await _claim_and_publish(
            content,
            trigger,
            profile_dir,
            repost=repost,
            retry_review=retry_review,
            lock_held=True,
        )
    finally:
        lock.release()


def _rejected(content_id: str, platform: str | None, error: str) -> dict[str, Any]:
    result: dict[str, Any] = {"outcome": "rejected", "content_id": content_id}
    if platform is not None:
        result["platform"] = platform
    result["error"] = error
    return result


def draft_image(content: dict[str, Any]) -> apis.Image | None:
    """The draft's stored image with its approved alt text, or ``None`` (M33).

    Raises ``FileNotFoundError`` when the draft names an image whose file is
    gone, so the attempt is recorded rather than posting text alone.
    """
    media_id = content.get("media_id")
    if not media_id:
        return None
    from autonomedia.core.database import get_media
    from autonomedia.media.files import stored_file

    row = get_media(str(media_id))
    path = stored_file(row) if row else None
    if row is None or path is None:
        raise FileNotFoundError(f"the image {media_id} of this draft is missing")
    return apis.Image(
        data=path.read_bytes(),
        mime=str(row["mime"]),
        width=int(row["width"]),
        height=int(row["height"]),
        alt=str(content.get("media_alt") or ""),
    )


def _claimed_image(content_id: str) -> tuple[apis.Image | None, str | None]:
    """The claimed draft's image, read after the claim (audit A7).

    The row is read again here, so alt text re-approved between the preflight
    and the claim is the alt text posted. Returns ``(image, None)``, or
    ``(None, reason)`` when the image file is gone: only that is caught, so an
    error raised while sending is never recorded as "nothing was sent".
    """
    from autonomedia.core.database import get_content

    current = get_content(content_id)
    if current is None:  # the claim holds the row; this is only defensive
        return None, f"draft {content_id} is gone"
    try:
        return draft_image(current), None
    except FileNotFoundError as exc:
        return None, str(exc)


async def _claim_and_publish(
    content: dict[str, Any],
    trigger: str,
    profile_dir: str,
    *,
    repost: bool,
    retry_review: bool,
    lock_held: bool = False,
) -> dict[str, Any]:
    """Re-check the scheduler's gates, claim, publish once and record it."""
    content_id = content["id"]
    platform = content["platform"]
    if trigger == SCHEDULER_TRIGGER:
        stop = await asyncio.to_thread(_scheduler_stop_reason, platform)
        if stop:
            logger.warning(f"Publish rejected for {content_id}: {stop}")
            return _rejected(content_id, platform, stop)
    attempt_id = await asyncio.to_thread(
        claim_content_for_publish, content_id, repost=repost, retry_review=retry_review
    )
    if attempt_id is None:
        logger.warning(f"Publish skipped for {content_id}: claim lost")
        return {
            "outcome": "skipped",
            "content_id": content_id,
            "platform": platform,
            "error": (
                "content is not approved, is paused or archived, is already "
                "published or awaiting review, or is already in flight"
            ),
        }

    logger.info(
        f"Publishing content {content_id} on {platform} (attempt {attempt_id}, "
        f"trigger={trigger})"
    )
    started = time.monotonic()
    try:
        if apis.uses_api(platform):
            # Official API: the key makes a repeated request a no-op (Mastodon).
            # M33: a draft with an image posts it, or nothing at all.
            image, missing = await asyncio.to_thread(_claimed_image, content_id)
            if missing is not None:
                result = {"status": FAILED, "error": f"{missing}; nothing was sent"}
            else:
                result = await apis.publish(
                    platform,
                    content["body"],
                    idempotency_key(content_id, attempt_id, repost=repost),
                    image=image,
                )
        else:
            handler = get_handler(
                platform, profile_dir, task_id=f"publish-{content_id[:8]}"
            )
            result = await _publish_one(
                handler,
                profile_dir,
                content_id,
                content["body"],
                platform,
                lock_held=lock_held,
            )
    except Exception as exc:  # noqa: BLE001 - recorded, not hidden
        logger.exception(f"Publish attempt {attempt_id} crashed")
        result = {
            "status": NEEDS_REVIEW,
            "error": f"{type(exc).__name__}: {exc}",
        }

    duration = time.monotonic() - started
    await asyncio.to_thread(
        finish_publish_attempt,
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
