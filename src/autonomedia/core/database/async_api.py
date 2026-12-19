"""``async_*`` wrappers over the sync functions, run in a worker thread."""

import asyncio
from collections.abc import Awaitable, Callable

from autonomedia.core.database.brands import (
    archive_brand,
    brand_coverage,
    create_brand,
    get_brand,
    list_brands,
    set_brand_handle,
    touch_brand,
    update_brand,
)
from autonomedia.core.database.connection import init_db
from autonomedia.core.database.connections import list_connections
from autonomedia.core.database.contents import (
    approve_content,
    approve_latest_contents_for_idea,
    get_content,
    get_content_variants,
    get_contents,
    latest_contents_for_ideas,
    list_contents,
    pause_content,
    resume_content,
    save_content,
)
from autonomedia.core.database.ideas import (
    add_idea_platform,
    approve_idea,
    archive_idea,
    edit_idea,
    get_idea,
    get_ideas_by_status,
    get_ready_ideas,
    idea_summary,
    remove_idea_platform,
    set_idea_kind,
    set_idea_policy,
    set_platform_publish_state,
    set_verification,
    store_idea,
    unarchive_idea,
    update_idea_status,
    upsert_imported_idea,
)
from autonomedia.core.database.post_history import (
    get_post_history,
    has_compose_attempt,
    latest_compose_attempt,
    latest_posts_for_ideas,
    mark_posted,
    record_compose,
    record_post,
    release_claim,
)
from autonomedia.core.database.publish_attempts import (
    claim_content_for_publish,
    finish_publish_attempt,
    mark_stale_attempts,
)
from autonomedia.core.database.runtime_flags import (
    clear_halt,
    pause_idea,
    pause_platform,
    resume_idea,
    resume_platform,
    runtime_flag,
    set_runtime_flag,
)
from autonomedia.core.database.scheduling import schedule_snapshot


# --- Async façade wrapper ---------------------------------------------------
# Callers that `await` these (scheduler.py, tests) get a coroutine; callers
# that do not (run_manual.py) can call the sync originals above directly.
def _to_async[**P, R](fn: Callable[P, R]) -> Callable[P, Awaitable[R]]:
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        # A worker thread, so SQLite (and a wait on ``_db_lock`` held by a
        # backup or another thread) never stalls the shared event loop.
        return await asyncio.to_thread(fn, *args, **kwargs)

    wrapper.__name__ = getattr(fn, "__name__", "wrapper")
    wrapper.__doc__ = getattr(fn, "__doc__", None)
    return wrapper


async_store_idea = _to_async(store_idea)


async_get_idea = _to_async(get_idea)


async_update_idea_status = _to_async(update_idea_status)


async_set_verification = _to_async(set_verification)


async_set_idea_policy = _to_async(set_idea_policy)


async_set_idea_kind = _to_async(set_idea_kind)


async_approve_idea = _to_async(approve_idea)


async_add_idea_platform = _to_async(add_idea_platform)


async_remove_idea_platform = _to_async(remove_idea_platform)


async_archive_idea = _to_async(archive_idea)


async_unarchive_idea = _to_async(unarchive_idea)


async_edit_idea = _to_async(edit_idea)


async_set_platform_publish_state = _to_async(set_platform_publish_state)


async_get_ready_ideas = _to_async(get_ready_ideas)


async_record_post = _to_async(record_post)


async_record_compose = _to_async(record_compose)


async_has_compose_attempt = _to_async(has_compose_attempt)


async_latest_compose_attempt = _to_async(latest_compose_attempt)


async_mark_posted = _to_async(mark_posted)


async_claim_content_for_publish = _to_async(claim_content_for_publish)


async_clear_halt = _to_async(clear_halt)


async_mark_stale_attempts = _to_async(mark_stale_attempts)


async_pause_idea = _to_async(pause_idea)


async_pause_platform = _to_async(pause_platform)


async_resume_idea = _to_async(resume_idea)


async_resume_platform = _to_async(resume_platform)


async_runtime_flag = _to_async(runtime_flag)


async_schedule_snapshot = _to_async(schedule_snapshot)


async_set_runtime_flag = _to_async(set_runtime_flag)


async_finish_publish_attempt = _to_async(finish_publish_attempt)


async_release_claim = _to_async(release_claim)


async_get_ideas_by_status = _to_async(get_ideas_by_status)


async_idea_summary = _to_async(idea_summary)


async_get_post_history = _to_async(get_post_history)


async_latest_posts_for_ideas = _to_async(latest_posts_for_ideas)


async_init_db = _to_async(init_db)


async_list_connections = _to_async(list_connections)


async_list_contents = _to_async(list_contents)


async_get_contents = _to_async(get_contents)


async_get_content = _to_async(get_content)


async_save_content = _to_async(save_content)


async_approve_content = _to_async(approve_content)


async_approve_latest_contents_for_idea = _to_async(approve_latest_contents_for_idea)


async_pause_content = _to_async(pause_content)


async_resume_content = _to_async(resume_content)


async_latest_contents_for_ideas = _to_async(latest_contents_for_ideas)


async_upsert_imported_idea = _to_async(upsert_imported_idea)


async_list_brands = _to_async(list_brands)


async_get_brand = _to_async(get_brand)


async_create_brand = _to_async(create_brand)


async_update_brand = _to_async(update_brand)


async_set_brand_handle = _to_async(set_brand_handle)


async_touch_brand = _to_async(touch_brand)


async_archive_brand = _to_async(archive_brand)


async_brand_coverage = _to_async(brand_coverage)


async_get_content_variants = _to_async(get_content_variants)
