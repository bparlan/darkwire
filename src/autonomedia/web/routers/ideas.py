"""Ideas router for creating content ideas via API."""

import asyncio
import json
import logging
import re
from typing import Annotated, Any, Literal, Self

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    field_validator,
    model_validator,
)

from autonomedia import (
    campaigns,
    frequency,
    library,
    quick,
    review_steps,
    worker,
    writing,
)
from autonomedia.content import brand_usage
from autonomedia.content.brands import unknown_brand_keys
from autonomedia.content.drafts import ensure_draft
from autonomedia.content.render import decorate_draft, discloses
from autonomedia.core import content_state
from autonomedia.core.config import CONNECTABLE_PLATFORMS, PLATFORMS
from autonomedia.core.content_state import APPROVED_STATES
from autonomedia.core.database import (
    UndoGone,
    UnknownIdea,
    add_idea_platform,
    async_add_idea_platform,
    async_approve_idea,
    async_approve_latest_contents_for_idea,
    async_archive_idea,
    async_get_idea,
    async_get_ideas_by_status,
    async_get_post_history,
    async_idea_summary,
    async_latest_contents_for_ideas,
    async_latest_posts_for_ideas,
    async_pause_idea,
    async_remove_idea_platform,
    async_resume_idea,
    async_set_idea_kind,
    async_set_idea_policy,
    async_set_platform_publish_state,
    async_store_idea,
    async_unarchive_idea,
    edit_idea,
    follow_category_rhythm,
    get_category,
    get_idea,
    ideas_of_note,
    join_campaign,
    list_categories,
    remove_idea_platform,
    set_idea_kind,
    set_idea_policy,
    undo_change,
)
from autonomedia.core.database.ideas import DEFAULT_CATEGORY
from autonomedia.core.database.schema import MAX_PAGE_SIZE
from autonomedia.core.idea_kind import (
    IDEA_CONTENT_MAX_CHARS,
    IDEA_TOPIC_MAX_CHARS,
    LIFETIME_DAYS_LIMIT,
    MAX_GAP_DAYS_LIMIT,
    ONE_SHOT,
    RECURRING,
    clean_hashtags,
    effective_max_gap_days,
)
from autonomedia.core.status import (
    FAILED,
    NEEDS_REVIEW,
    PENDING_REWRITE,
    PUBLISHED,
    PUBLISHING,
    READY_TO_POST,
)
from autonomedia.core.targets import idea_targets
from autonomedia.lifecycle import apply_states, eligible_ids, with_states
from autonomedia.research.store import get_topic
from autonomedia.review_steps import STANDS_READY, STANDS_REVIEW
from autonomedia.web.routers.notes import note_errors
from autonomedia.web.validation import require_platform

logger = logging.getLogger("api_ideas")

router = APIRouter(prefix="/ideas", tags=["ideas"])

# ``GET /ideas`` page size: the dashboard asks for 500; larger asks are clamped.
# One page size for the router and the database (audit v2.0 D7).
IDEAS_LIST_MAX_LIMIT = MAX_PAGE_SIZE


LINK_MAX_CHARS = 2000
JOIN_LIMIT = 100


def _connectable_only(value: list[str] | None) -> list[str] | None:
    unknown = sorted(set(value or ()) - set(CONNECTABLE_PLATFORMS))
    if unknown:
        raise ValueError(
            f"unknown platform(s): {', '.join(unknown)}; "
            f"expected any of {', '.join(CONNECTABLE_PLATFORMS)}"
        )
    return value


def _http_link(value: str | None) -> str | None:
    """A web address, or empty; anything else is refused."""
    if value is None:
        return None
    link = value.strip()
    if link and not re.match(r"https?://[^\s]+$", link, re.IGNORECASE):
        raise ValueError("the link must start with https:// or http://")
    return link


Link = Annotated[
    str | None, Field(max_length=LINK_MAX_CHARS), AfterValidator(_http_link)
]
Hashtags = Annotated[
    list[str] | None,
    AfterValidator(lambda value: None if value is None else clean_hashtags(value)),
]


class Rhythm(BaseModel):
    """How often an idea posts: its category's rhythm, or its own."""

    follow: bool = False
    kind: Literal["one_shot", "recurring"] = RECURRING
    every_days: float | None = Field(default=None, gt=0, le=365)
    lifetime_days: float | None = Field(default=None, gt=0, le=LIFETIME_DAYS_LIMIT)
    #: A one-time idea: everywhere at once, not over a week (M47S2).
    right_away: bool = False

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if not self.follow and self.kind == RECURRING and self.every_days is None:
            raise ValueError("a repeating idea needs every_days")
        return self


class IdeaCreate(BaseModel):
    """Request body for a new idea: topic, base text, targets and rhythm.

    With ``category`` the idea follows that category unless ``frequency`` says
    otherwise. Without it, the older rhythm fields apply as given.
    """

    topic: str = Field(min_length=1, max_length=IDEA_TOPIC_MAX_CHARS)
    content: str = Field(min_length=1, max_length=IDEA_CONTENT_MAX_CHARS)
    platforms: list[str] | None = Field(
        default=None, max_length=len(CONNECTABLE_PLATFORMS)
    )
    cooldown_hours: float = Field(default=168.0, ge=0, le=8760)
    lifetime_days: float | None = Field(default=None, gt=0, le=LIFETIME_DAYS_LIMIT)
    kind: Literal["one_shot", "recurring"] = ONE_SHOT
    max_gap_days: float | None = Field(default=None, gt=0, le=MAX_GAP_DAYS_LIMIT)
    category: str | None = Field(default=None, max_length=60)
    frequency: Rhythm | None = None
    link_url: Link = None
    hashtags: Hashtags = None
    # The hot topic this idea was started from (plan Phase 7 lineage).
    source_topic_id: int | None = Field(default=None, gt=0)
    # The open note it is made from (M41S1).
    source_note_id: str | None = Field(default=None, max_length=100)
    # What its posts are written in; unset: the language of the text (M41S3).
    post_language: Literal["en", "tr"] | None = None
    # Ideas it forms one campaign with, from here on (M39S1).
    join_ideas: list[Annotated[str, Field(max_length=100)]] = Field(
        default=[], max_length=JOIN_LIMIT
    )

    @field_validator("platforms")
    @classmethod
    def _connectable(cls, value: list[str] | None) -> list[str] | None:
        return _connectable_only(value)


class QuickText(BaseModel):
    """What was typed into the quick box."""

    text: str = Field(max_length=IDEA_CONTENT_MAX_CHARS)
    #: The note the text comes from: an answer about a campaign or a post offers it.
    note_id: str | None = Field(default=None, max_length=100)


class IdeaEdit(BaseModel):
    """Omitted fields stay as they are."""

    topic: str | None = Field(
        default=None, min_length=1, max_length=IDEA_TOPIC_MAX_CHARS
    )
    base_content: str | None = Field(default=None, max_length=IDEA_CONTENT_MAX_CHARS)
    category: str | None = Field(default=None, max_length=60)
    frequency: Rhythm | None = None
    link_url: Link = None
    hashtags: Hashtags = None
    platforms: list[str] | None = Field(
        default=None, min_length=1, max_length=len(CONNECTABLE_PLATFORMS)
    )

    @field_validator("platforms")
    @classmethod
    def _connectable(cls, value: list[str] | None) -> list[str] | None:
        return _connectable_only(value)


class IdeasChange(BaseModel):
    """One change to several ideas; omitted fields stay as they are."""

    idea_ids: list[Annotated[str, Field(max_length=100)]] = Field(
        min_length=1, max_length=IDEAS_LIST_MAX_LIMIT
    )
    category: str | None = Field(default=None, max_length=60)
    frequency: Rhythm | None = None
    add_platforms: list[str] = Field(default=[], max_length=len(CONNECTABLE_PLATFORMS))
    remove_platforms: list[str] = Field(
        default=[], max_length=len(CONNECTABLE_PLATFORMS)
    )
    paused: bool | None = None
    archived: bool | None = None

    @field_validator("add_platforms", "remove_platforms")
    @classmethod
    def _connectable(cls, value: list[str]) -> list[str]:
        return _connectable_only(value) or []

    @model_validator(mode="after")
    def _one_direction(self) -> Self:
        if both := set(self.add_platforms) & set(self.remove_platforms):
            raise ValueError(f"both added and removed: {', '.join(sorted(both))}")
        return self


class ChangeUndo(BaseModel):
    """``undo`` as the change answered it."""

    undo: str = Field(max_length=100)


class IdeaKind(BaseModel):
    """``max_gap_days`` omitted keeps it; ``null`` follows the setting."""

    kind: Literal["one_shot", "recurring"]
    max_gap_days: float | None = Field(default=None, gt=0, le=MAX_GAP_DAYS_LIMIT)


class IdeaPolicy(BaseModel):
    """Request body for an idea's repeat cooldown and optional lifetime window."""

    cooldown_hours: float = Field(ge=0, le=8760)
    lifetime_days: float | None = Field(default=None, gt=0, le=LIFETIME_DAYS_LIMIT)


class PlatformApproval(BaseModel):
    """Request body that approves (or, with ``verified=false``, revokes) a platform."""

    platform: str
    verified: bool = True


class PlatformPublishState(BaseModel):
    """Request body for the per-platform publishing switch."""

    enabled: bool


class PlatformTarget(BaseModel):
    """Request body that adds (``true``) or removes (``false``) a platform target."""

    targeted: bool


def _serialize_idea(idea: dict[str, Any]) -> dict[str, Any]:
    """Decode the JSON-encoded columns so clients get usable types."""
    return {
        **idea,
        "platforms": idea_targets(idea.get("platforms")),
        "verification_status": json.loads(idea.get("verification_status") or "{}"),
        "hashtags": json.loads(idea.get("hashtags") or "[]"),
        "mentions": json.loads(idea.get("mentions") or "{}"),
        "max_gap_days_effective": effective_max_gap_days(idea),
        "category": idea.get("type"),
        "follows_category": not idea.get("own_frequency", 1),
    }


def _platform_states(
    idea: dict[str, Any], contents: list[dict[str, Any]], stands: dict[str, str]
) -> list[dict[str, Any]]:
    """One row per platform: targeted or not, latest draft state, warnings.

    ``stands`` is ``ready``, ``review`` or ``None`` over all the platform's
    texts (``review_steps.standing``); ``state`` is the newest text's alone.
    """
    targets = set(idea["platforms"])
    drafts = {draft["platform"]: draft for draft in contents}
    states: list[dict[str, Any]] = []
    for platform in PLATFORMS:
        draft = drafts.get(platform)
        states.append(
            {
                "platform": platform,
                "targeted": platform in targets,
                "state": draft["state"] if draft else None,
                "stands": stands.get(platform),
                "spec_id": draft["spec_id"] if draft else None,
                "warnings": list(draft.get("warnings") or []) if draft else [],
            }
        )
    return states


def _coverage(states: list[dict[str, Any]]) -> dict[str, int]:
    """Summarize targeted platforms: drafts, approvals and warnings."""
    targeted = [state for state in states if state["targeted"]]
    return {
        "targets": len(targeted),
        "drafted": sum(1 for state in targeted if state["state"]),
        "approved": sum(1 for state in targeted if _is_approved(state)),
        "warnings": sum(len(state["warnings"]) for state in targeted),
    }


def _is_approved(state: dict[str, Any]) -> bool:
    return state["stands"] == STANDS_READY or state["state"] in APPROVED_STATES


def _shown_state(idea: dict[str, Any], states: list[dict[str, Any]]) -> str:
    """Where the idea stands now, read from its texts.

    The stored ``status`` keeps an old failure after later posts went out, and
    counts drafts Review does not ask about, so the pages show this instead.
    """
    if idea.get("archived_at"):
        return content_state.ARCHIVED
    if idea.get("paused_at"):
        return content_state.PAUSED
    texts = [state for state in states if state["targeted"] and state["state"]]
    found = {state["state"] for state in texts}
    if content_state.FAILED in found:
        return FAILED
    if any(state["stands"] == STANDS_REVIEW for state in texts):
        return NEEDS_REVIEW
    if idea["status"] == PUBLISHING:
        return PUBLISHING
    if any(state["stands"] == STANDS_READY for state in texts):
        return READY_TO_POST
    if content_state.NEEDS_REVIEW in found:
        return NEEDS_REVIEW
    if found & {content_state.PUBLISHED, content_state.USED}:
        return PUBLISHED
    if content_state.PAUSED in found:
        return content_state.PAUSED
    # A draft only where the platform is turned off; else nothing usable is left.
    return content_state.DRAFT if content_state.DRAFT in found else PENDING_REWRITE


RHYTHM_FIELDS = {"kind", "cooldown_hours", "lifetime_days", "max_gap_days"}


async def _category(key: str | None) -> dict[str, Any] | None:
    """The category named in a request; 422 when there is none of that key."""
    if key is None:
        return None
    found = await asyncio.to_thread(get_category, key)
    if found is None:
        raise HTTPException(status_code=422, detail=f"unknown category: {key}")
    return found


def _own_rhythm(rhythm: Rhythm) -> dict[str, Any]:
    """An idea's own rhythm as the table's columns."""
    return frequency.own_rhythm(
        rhythm.kind, rhythm.every_days, rhythm.lifetime_days, rhythm.right_away
    )


@router.post("", status_code=201)
async def create_idea(payload: IdeaCreate) -> dict[str, Any]:
    """Create a new content idea with status pending_rewrite."""
    target_platforms = payload.platforms or ["mastodon"]
    if payload.source_topic_id is not None and (
        await asyncio.to_thread(get_topic, payload.source_topic_id) is None
    ):
        raise HTTPException(422, f"No topic {payload.source_topic_id}.")

    for other in payload.join_ideas:
        if await async_get_idea(other) is None:
            raise HTTPException(422, f"No idea {other} to join.")

    category = await _category(payload.category)
    rhythm: dict[str, Any] = {
        "kind": payload.kind,
        "cooldown_hours": payload.cooldown_hours,
        "lifetime_days": payload.lifetime_days,
        "max_gap_days": payload.max_gap_days,
    }
    follow = False
    if payload.frequency is not None and not payload.frequency.follow:
        rhythm = _own_rhythm(payload.frequency)
    elif category is not None or payload.frequency is not None:
        follow = payload.frequency is not None or not (
            RHYTHM_FIELDS & payload.model_fields_set
        )
    hashtags = payload.hashtags
    if hashtags is None and category is not None:
        hashtags = category["hashtags"]

    with note_errors(unknown=422):
        idea_id = await async_store_idea(
            topic=payload.topic,
            base_content=payload.content,
            platforms=target_platforms,
            **rhythm,
            source_topic_id=payload.source_topic_id,
            category=category["key"] if category else DEFAULT_CATEGORY,
            follow=follow,
            link_url=payload.link_url or None,
            hashtags=hashtags,
            source_note_id=payload.source_note_id,
            post_language=payload.post_language,
        )
    if payload.join_ideas:
        await asyncio.to_thread(
            join_campaign, [*payload.join_ideas, idea_id], payload.topic
        )
    stored = await async_get_idea(idea_id)
    assert stored is not None

    logger.info(f"Created idea {idea_id} with status {PENDING_REWRITE}")

    return {
        "idea_id": idea_id,
        "topic": payload.topic,
        "status": PENDING_REWRITE,
        "platforms": target_platforms,
        "category": stored["type"],
        "follows_category": not stored["own_frequency"],
        "cooldown_hours": stored["cooldown_hours"],
        "lifetime_days": stored["lifetime_days"],
        "kind": stored["kind"],
        "max_gap_days": stored["max_gap_days"],
        "source_topic_id": payload.source_topic_id,
    }


@router.get("")
async def list_ideas(
    status: str | None = None,
    q: str | None = None,
    platform: str | None = None,
    batch_id: str | None = None,
    limit: int = 100,
    offset: int = 0,
    archived: bool = False,
) -> list[dict[str, Any]]:
    """Return ideas with optional filters.

    ``status`` matches the canonical status constants (e.g.
    ``pending_rewrite``). ``q`` searches topic, body and id; ``platform``
    matches targeted platforms and ``batch_id`` groups imported rows. Each
    idea also carries its latest attempt per platform. Archived ideas are
    left out; ``archived=true`` lists only them. ``limit`` is clamped to
    1..``IDEAS_LIST_MAX_LIMIT`` and ``offset`` to 0 or more.
    """
    limit = max(1, min(limit, IDEAS_LIST_MAX_LIMIT))
    offset = max(0, offset)
    ideas = await async_get_ideas_by_status(
        status,
        q=q,
        platform=platform,
        batch_id=batch_id,
        archived=archived,
        limit=limit,
        offset=offset,
    )
    idea_ids = [idea["id"] for idea in ideas]
    latest = await async_latest_posts_for_ideas(idea_ids)
    contents = await async_latest_contents_for_ideas(idea_ids)
    flat = [row for rows in contents.values() for row in rows]
    eligible = await asyncio.to_thread(eligible_ids) if flat else set()
    stands = await asyncio.to_thread(review_steps.standing) if flat else {}
    aliases = await asyncio.to_thread(brand_usage.current_aliases)
    labels = {c["key"]: c["label"] for c in await asyncio.to_thread(list_categories)}
    results: list[dict[str, Any]] = []
    for idea in ideas:
        serialized = _serialize_idea(idea)
        drafts = [
            decorate_draft(row)
            for row in apply_states(contents.get(idea["id"], []), eligible)
        ]
        states = _platform_states(serialized, drafts, stands.get(idea["id"], {}))
        results.append(
            {
                **serialized,
                "category_label": labels.get(idea["type"], idea["type"]),
                "latest_posts": latest.get(idea["id"], {}),
                "contents": drafts,
                "platform_states": states,
                "state": _shown_state(idea, states),
                "coverage": _coverage(states),
                # Handles typed by hand that a brand token could carry.
                "typed_brands": brand_usage.typed_brands(
                    idea.get("base_content") or "", aliases
                ),
            }
        )
    return results


@router.get("/summary")
async def summary() -> dict[str, int]:
    """Header counts for the Ideas and Contents surfaces."""
    stands = await asyncio.to_thread(review_steps.standing)
    waiting = sum(STANDS_REVIEW in found.values() for found in stands.values())
    return {"needs_review": waiting, **await async_idea_summary()}


@router.post("/read")
def read_text(payload: QuickText) -> dict[str, Any]:
    """What a new idea from this text would be; stores nothing (no model)."""
    about = ideas_of_note(payload.note_id) if payload.note_id else []
    return quick.read(payload.text, about)


@router.post("/{idea_id}/write", status_code=202)
async def write_drafts(idea_id: str, tasks: BackgroundTasks) -> dict[str, bool]:
    """Write the idea's missing drafts in the background; nothing is approved."""
    if await async_get_idea(idea_id) is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    queued = await asyncio.to_thread(writing.queue, idea_id)
    if worker.running():
        worker.wake()
    else:
        tasks.add_task(worker.run_one, writing.JOB_KIND)
    return {"queued": queued}


class FurtherText(BaseModel):
    """One more text for an idea."""

    content: str = Field(min_length=1, max_length=IDEA_CONTENT_MAX_CHARS)


@router.post("/{idea_id}/texts", status_code=201)
async def add_idea_text(
    idea_id: str, payload: FurtherText, tasks: BackgroundTasks
) -> dict[str, Any]:
    """Give the idea one more text; the texts take turns. Its drafts are queued."""
    try:
        new = await asyncio.to_thread(campaigns.add_text, idea_id, payload.content)
    except UnknownIdea as exc:
        raise HTTPException(status_code=404, detail="Idea not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"idea_id": new, **await write_drafts(new, tasks)}


@router.post("/bulk")
def change_several(payload: IdeasChange) -> dict[str, Any]:
    """Change several ideas at once; drafts keep their text.

    ``outdated`` lists drafts written under the other ``#ad`` rule; ``undo``
    takes the change back while it is the last one.
    """
    if payload.category is not None and get_category(payload.category) is None:
        raise HTTPException(422, f"unknown category: {payload.category}")
    rhythm = payload.frequency
    try:
        return library.change(
            payload.idea_ids,
            category=payload.category,
            rhythm=_own_rhythm(rhythm) if rhythm and not rhythm.follow else None,
            follow=bool(rhythm and rhythm.follow),
            add_platforms=payload.add_platforms,
            remove_platforms=payload.remove_platforms,
            paused=payload.paused,
            archived=payload.archived,
        )
    except UnknownIdea as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/bulk/undo")
def undo_several(payload: ChangeUndo) -> dict[str, Any]:
    """Take back the last bulk change, approvals it withdrew included."""
    try:
        return {"restored": undo_change(payload.undo)}
    except UndoGone as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{idea_id}/posts")
async def list_post_history(idea_id: str) -> dict[str, Any]:
    """Return every recorded posting attempt for an idea, newest first."""
    if await async_get_idea(idea_id) is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    return {"idea_id": idea_id, "posts": await async_get_post_history(idea_id)}


@router.post("/{idea_id}/approve-drafts")
async def approve_latest_drafts(idea_id: str) -> dict[str, Any]:
    """Approve the latest generated draft on every platform for one idea.

    Operator-edited rows are skipped; the response names them so the caller
    knows they still need individual review.
    """
    if await async_get_idea(idea_id) is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    result = await async_approve_latest_contents_for_idea(idea_id)
    logger.info(
        f"Bulk approval for {idea_id}: {len(result['approved'])} approved, "
        f"{len(result['skipped'])} skipped"
    )
    return result


@router.post("/{idea_id}/platforms/{platform}/draft")
async def prepare_platform_draft(idea_id: str, platform: str) -> dict[str, Any]:
    """Add a platform target and store its first draft, without approving.

    Targeting and publishing are separate decisions: this endpoint lets the
    operator add a platform from the publishing column, then the normal
    approval switch remains the only way to make the draft schedulable.
    """
    platform = platform.lower()
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS, status_code=422)

    idea = await async_add_idea_platform(idea_id, platform)
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")

    try:
        draft = await ensure_draft(idea, platform)
    except Exception as exc:  # noqa: BLE001 - gateway failure is operator-visible
        # The detail stays generic; the exception (which may quote the
        # gateway's reply) goes to the log only.
        logger.exception(f"Failed to prepare {platform} draft for idea {idea_id}")
        raise HTTPException(
            status_code=502,
            detail="draft generation failed; see the server log for details",
        ) from exc

    logger.info(f"Added {platform} target and stored its first draft for {idea_id}")
    updated = await async_get_idea(idea_id)
    return {"idea": _serialize_idea(updated or idea), "draft": draft}


@router.post("/{idea_id}/platforms/{platform}/publish")
async def set_platform_publish(
    idea_id: str, platform: str, payload: PlatformPublishState
) -> dict[str, Any]:
    """Enable or disable publishing for one idea and platform.

    The switch approves or revokes the newest draft for that pair. A missing
    draft is a conflict, not a server error, because the operator can generate
    drafts and try again.
    """
    try:
        result = await async_set_platform_publish_state(
            idea_id, platform, payload.enabled
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if result is None or result.get("idea") is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    logger.info(f"Set {platform} publishing for idea {idea_id} to {payload.enabled}")
    content = result["content"]
    if content is not None:
        (content,) = await asyncio.to_thread(with_states, [content])
    return {"idea": _serialize_idea(result["idea"]), "content": content}


@router.post("/{idea_id}/pause")
async def pause_idea(idea_id: str) -> dict[str, Any]:
    """Pause every approved content of one idea without revoking approval."""
    idea = await async_pause_idea(idea_id)
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    return _serialize_idea(idea)


@router.post("/{idea_id}/resume")
async def resume_idea(idea_id: str) -> dict[str, Any]:
    """Clear the idea-level pause; per-content pauses stay untouched."""
    idea = await async_resume_idea(idea_id)
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    return _serialize_idea(idea)


@router.put("/{idea_id}/platforms/{platform}")
async def set_platform_target(
    idea_id: str, platform: str, payload: PlatformTarget
) -> dict[str, Any]:
    """Add or remove a platform target without generating or approving."""
    platform = platform.lower()
    require_platform(platform, allowed=CONNECTABLE_PLATFORMS, status_code=422)
    if payload.targeted:
        idea = await async_add_idea_platform(idea_id, platform)
    else:
        idea = await async_remove_idea_platform(idea_id, platform)
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    return _serialize_idea(idea)


@router.post("/{idea_id}/archive")
async def archive_idea(idea_id: str) -> dict[str, Any]:
    """Archive an idea instead of deleting it (plan D9).

    Drafts and posting history stay whole; it leaves the Ideas list and the
    queue until it is unarchived. Nothing deletes an idea.
    """
    idea = await async_archive_idea(idea_id)
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    logger.info(f"Archived idea {idea_id}")
    return _serialize_idea(idea)


def _apply_edit(
    before: dict[str, Any],
    payload: IdeaEdit,
    topic: str | None,
    body: str | None,
    category: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str], bool]:
    """Store every change of one edit (sync); whether drafts are now outdated."""
    idea_id = before["id"]
    result = edit_idea(
        idea_id,
        topic=topic,
        base_content=body,
        category=category["key"] if category else None,
        link_url=payload.link_url,
        hashtags=payload.hashtags,
    )
    assert result is not None
    _idea, changed = result
    if payload.frequency is not None:
        if payload.frequency.follow:
            follow_category_rhythm(idea_id)
        else:
            own = _own_rhythm(payload.frequency)
            set_idea_policy(idea_id, own["cooldown_hours"], own["lifetime_days"])
            set_idea_kind(
                idea_id,
                own["kind"],
                own["max_gap_days"],
                right_away=own["right_away"],
            )
        changed = [*changed, "frequency"]
    if payload.platforms is not None:
        targets = set(idea_targets(before["platforms"]))
        for platform in sorted(set(payload.platforms) - targets):
            add_idea_platform(idea_id, platform)
        for platform in sorted(targets - set(payload.platforms)):
            remove_idea_platform(idea_id, platform)
        if set(payload.platforms) != targets:
            changed = [*changed, "platforms"]
    after = get_idea(idea_id)
    assert after is not None
    outdated = bool({"base_content", "link_url", "hashtags"} & set(changed)) or (
        discloses(str(before["type"])) != discloses(str(after["type"]))
    )
    return after, changed, outdated


@router.patch("/{idea_id}")
async def patch_idea(idea_id: str, payload: IdeaEdit) -> dict[str, Any]:
    """Change an idea; drafts keep their text.

    ``drafted`` lists the platforms whose live draft was written from the old
    text, link, hashtags or ``#ad`` rule, so the operator can redraft them (``POST
    /api/contents/{idea}/{platform}/rerender``). ``unknown_brands`` lists
    ``{{brand:key}}`` tokens no brand has: saved, but a draft would block.
    """
    topic = payload.topic.strip() if payload.topic is not None else None
    if topic == "":
        raise HTTPException(status_code=422, detail="topic must not be empty")
    body = payload.base_content
    if body is not None and not body.strip():
        raise HTTPException(status_code=422, detail="base content must not be empty")
    category = await _category(payload.category)
    before = await async_get_idea(idea_id)
    if before is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    outcome = await asyncio.to_thread(
        _apply_edit, before, payload, topic, body, category
    )
    idea, changed, redraft = outcome
    drafted: list[str] = []
    if redraft:
        latest = await async_latest_contents_for_ideas([idea_id])
        drafted = sorted({row["platform"] for row in latest.get(idea_id, [])})
    logger.info(f"Edited idea {idea_id}: {', '.join(changed) or 'no change'}")
    return {
        "idea": _serialize_idea(idea),
        "changed": changed,
        "drafted": drafted,
        "unknown_brands": await asyncio.to_thread(
            unknown_brand_keys, idea.get("base_content") or ""
        ),
    }


@router.post("/{idea_id}/brand-tokens")
async def use_brand_tokens(idea_id: str) -> dict[str, Any]:
    """Replace the handles typed in the base content with brand tokens.

    Same answer as ``PATCH``: drafts keep their text, ``drafted`` lists the
    platforms to offer a redraft for; ``converted`` lists what changed.
    """
    result = await asyncio.to_thread(brand_usage.convert_idea, idea_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    idea, changed, converted = result
    drafted: list[str] = []
    if changed:
        latest = await async_latest_contents_for_ideas([idea_id])
        drafted = sorted({row["platform"] for row in latest.get(idea_id, [])})
    logger.info(f"Brand tokens for idea {idea_id}: {len(converted)} converted")
    return {
        "idea": _serialize_idea(idea),
        "changed": changed,
        "converted": converted,
        "drafted": drafted,
    }


@router.post("/{idea_id}/unarchive")
async def unarchive_idea(idea_id: str) -> dict[str, Any]:
    """Bring an archived idea back with its drafts and approvals."""
    idea = await async_unarchive_idea(idea_id)
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    logger.info(f"Unarchived idea {idea_id}")
    return _serialize_idea(idea)


@router.post("/{idea_id}/policy")
async def set_policy(idea_id: str, payload: IdeaPolicy) -> dict[str, Any]:
    """Set the repeat cadence and lifetime window for one idea.

    The window opens at the idea's first published appearance; an empty
    ``lifetime_days`` keeps it evergreen. A policy change never touches
    approvals or stored drafts.
    """
    idea = await async_set_idea_policy(
        idea_id, payload.cooldown_hours, payload.lifetime_days
    )
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    logger.info(
        f"Policy for {idea_id}: cooldown {payload.cooldown_hours}h, "
        f"lifetime {payload.lifetime_days}d"
    )
    return _serialize_idea(idea)


@router.post("/{idea_id}/kind")
async def set_kind(idea_id: str, payload: IdeaKind) -> dict[str, Any]:
    """Make an idea one-shot or recurring, optionally with its own longest gap.

    A recurring idea must appear on every platform it targets at least once
    per ``max_gap_days`` (``null``: the ``recurring_max_gap_days`` setting).
    Approvals, drafts and history are untouched.
    """
    if "max_gap_days" in payload.model_fields_set:
        idea = await async_set_idea_kind(idea_id, payload.kind, payload.max_gap_days)
    else:
        idea = await async_set_idea_kind(idea_id, payload.kind)
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")
    logger.info(f"Kind for {idea_id}: {payload.kind} (max gap {idea['max_gap_days']})")
    return _serialize_idea(idea)


@router.post("/{idea_id}/approve")
async def approve_platform(idea_id: str, payload: PlatformApproval) -> dict[str, Any]:
    """Approve or revoke a platform for an idea.

    Any verified platform makes the idea schedulable; revoking the last one
    returns it to the rewrite queue. Unknown platforms are rejected.
    """
    try:
        idea = await async_approve_idea(idea_id, payload.platform, payload.verified)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if idea is None:
        raise HTTPException(status_code=404, detail="Idea not found")

    logger.info(
        f"Set {payload.platform} verification to {payload.verified} "
        f"for idea {idea_id}; status {idea['status']}"
    )
    return _serialize_idea(idea)
