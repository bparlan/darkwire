"""``/api/connect``: connect platforms without pasting keys (M28S1).

Plain ``def`` routes: each calls one action as the operator in FastAPI's
threadpool, so SQLite and the platform calls never run on the event loop.
"""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autonomedia import actions
from autonomedia.actions import ActionError

router = APIRouter(prefix="/connect", tags=["connect"])

#: HTTP status per action error code.
HTTP_STATUS = {"invalid": 422, "not_found": 404, "refused": 403, "conflict": 409}
#: Longest value the dialog sends (a signature is 132 characters).
FIELD_MAX_CHARS = 512


class StartRequest(BaseModel):
    """Begin a connect flow: the platform, its method and that method's input."""

    platform: str = Field(max_length=40)
    method: str = Field(max_length=40)
    address: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    fid: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    instance: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    account: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)


class FinishRequest(BaseModel):
    """Finish a connect flow with the wallet's signature or the pasted code."""

    flow_id: str = Field(max_length=FIELD_MAX_CHARS)
    signature: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    code: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)


def _run(name: str, params: dict[str, Any]) -> Any:
    try:
        return actions.run(
            name,
            {key: value for key, value in params.items() if value is not None},
            origin="operator",
        )
    except ActionError as exc:
        raise HTTPException(HTTP_STATUS[exc.code], detail=exc.as_dict()) from None


@router.get("/status")
def connect_status() -> Any:
    """Every connectable platform: connected or not, how, and its methods."""
    return _run("connect.status", {})


@router.post("/start")
def connect_start(payload: StartRequest) -> Any:
    """Start a flow; the answer says what to sign or open."""
    return _run("connect.start", payload.model_dump())


@router.post("/finish")
def connect_finish(payload: FinishRequest) -> Any:
    """Finish a flow; the credential is stored on success."""
    return _run("connect.finish", payload.model_dump())
