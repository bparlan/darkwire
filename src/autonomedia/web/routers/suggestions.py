"""``/api/suggestions`` (M29S1) and ``/api/progress`` (M29S2).

Plain ``def`` routes: each calls one action as the operator in FastAPI's
threadpool, so SQLite never runs on the event loop. "Read now" queues an
``observe`` job per readable platform and wakes the worker.
"""

from typing import Any

from fastapi import APIRouter, HTTPException

from autonomedia import actions, worker
from autonomedia.actions import ActionError
from autonomedia.core import jobs
from autonomedia.observe import job as observe

router = APIRouter(prefix="/suggestions", tags=["suggestions"])
#: ``/api/progress``: the setup quest line, quests and scorecard (M29S2).
progress_router = APIRouter(prefix="/progress", tags=["progress"])

#: HTTP status per action error code.
HTTP_STATUS = {"invalid": 422, "not_found": 404, "refused": 403, "conflict": 409}


def _run(name: str, params: dict[str, Any]) -> Any:
    try:
        return actions.run(name, params, origin="operator")
    except ActionError as exc:
        raise HTTPException(HTTP_STATUS[exc.code], detail=exc.as_dict()) from None


@router.get("")
def list_suggestions(status: str = "open") -> Any:
    """Cards with ``status`` (open by default) and the last read per platform."""
    return _run("suggestions.list", {"status": status})


@router.post("/{card_id}/accept")
def accept_suggestion(card_id: int) -> Any:
    """Run the card's one action as the operator and close the card."""
    return _run("suggestions.accept", {"id": card_id})


@router.post("/{card_id}/dismiss")
def dismiss_suggestion(card_id: int) -> Any:
    """Close the card until its proposal changes."""
    return _run("suggestions.dismiss", {"id": card_id})


@progress_router.get("")
def progress() -> dict[str, Any]:
    """Quest line, quests, scorecard, streak and recap, with ``show_progress``."""
    from autonomedia.core.config import settings

    return {
        "show_progress": settings.show_progress,
        "ladder": _run("progress.show", {})["platforms"],
        "quests": _run("quests.list", {})["quests"],
        "scorecard": _run("scorecard.show", {})["scopes"],
        "streak": _run("streak.show", {}),
        "recap": _run("recap.show", {}),
    }


@router.post("/read")
def read_now() -> dict[str, Any]:
    """Queue a history read for every readable platform; the worker runs it now."""
    queued = [
        p
        for p in observe.platforms()
        if jobs.enqueue(observe.JOB_KIND, p, {"platform": p}) is not None
    ]
    worker.wake()
    return {"queued": queued, "worker": worker.running()}
