"""``/api/connect``: connect platforms without pasting keys (M28S1).

Plain ``def`` routes: each calls one action as the operator in FastAPI's
threadpool, so SQLite and the platform calls never run on the event loop.
"""

from html import escape
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from autonomedia import actions
from autonomedia.actions import ActionError

router = APIRouter(prefix="/connect", tags=["connect"])

#: HTTP status per action error code.
HTTP_STATUS = {"invalid": 422, "not_found": 404, "refused": 403, "conflict": 409}
#: Longest value the dialog sends (a signature is 132 characters).
FIELD_MAX_CHARS = 512
#: A pasted redirect address can be long (code, state and issuer).
CODE_MAX_CHARS = 4096


class StartRequest(BaseModel):
    """Begin a connect flow: the platform, its method and that method's input."""

    platform: str = Field(max_length=40)
    method: str = Field(max_length=40)
    address: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    fid: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    instance: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    account: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    redirect_uri: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    bunker: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    handle: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)


class FinishRequest(BaseModel):
    """Finish a connect flow with the wallet's signature or the pasted code."""

    flow_id: str = Field(max_length=FIELD_MAX_CHARS)
    signature: str | None = Field(default=None, max_length=FIELD_MAX_CHARS)
    code: str | None = Field(default=None, max_length=CODE_MAX_CHARS)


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


@router.get("/flow/{flow_id}")
def connect_flow(flow_id: str) -> Any:
    """Whether a started flow is pending, finished or expired (the dialog polls)."""
    return _run("connect.flow", {"flow_id": flow_id})


@router.post("/start")
def connect_start(payload: StartRequest) -> Any:
    """Start a flow; the answer says what to sign, open or choose."""
    return _run("connect.start", payload.model_dump())


@router.post("/finish")
def connect_finish(payload: FinishRequest) -> Any:
    """Finish a flow; the credential is stored on success."""
    return _run("connect.finish", payload.model_dump())


#: Not under ``/api``: Bluesky's authorization server sends the browser here.
callback_router = APIRouter(tags=["connect"])

_PAGE = (
    "<!doctype html><meta charset=utf-8><title>Darkwire</title>"
    "<body style='font-family:system-ui;padding:3rem'>"
    "<h1>{title}</h1><p>{detail}</p><p><a href='/'>Back to Darkwire</a></p>"
)


@callback_router.get("/connect/callback/bluesky", response_class=HTMLResponse)
def bluesky_callback(request: Request) -> HTMLResponse:
    """Finish a Bluesky OAuth flow when the authorization server redirects back.

    ``state`` names the pending flow; nothing else is trusted from the URL.
    """
    state = request.query_params.get("state", "")
    if not state:
        return HTMLResponse(
            _PAGE.format(title="Not connected", detail="No state in the answer."), 400
        )
    try:
        result = actions.run(
            "connect.finish",
            {"flow_id": state, "code": str(request.url)},
            origin="operator",
        )
    except ActionError as exc:
        return HTMLResponse(
            _PAGE.format(title="Not connected", detail=escape(exc.message)),
            HTTP_STATUS[exc.code],
        )
    return HTMLResponse(
        _PAGE.format(title="Bluesky connected", detail=escape(result["detail"]))
    )
