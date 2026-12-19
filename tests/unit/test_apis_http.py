"""The plumbing the API clients share (``apis/_http.py``)."""

from __future__ import annotations

import asyncio
import logging
import os
import stat

import httpx
import pytest

from autonomedia.apis import ApiError, AuthError, NotSent, _http
from autonomedia.apis.token_store import PRIVATE_FILE_MODE, write_private_json
from autonomedia.core.logging import configure_logging


def test_missing_env_names_only_what_is_empty():
    assert _http.missing_env(("A", "x"), ("B", "y")) is None
    assert _http.missing_env(("A", ""), ("B", "y")) == "A is not set in .env"
    assert _http.missing_env(("A", ""), ("B", "")) == "A and B are not set in .env"


def test_bearer_header():
    assert _http.bearer("t") == {"Authorization": "Bearer t"}


def _refusal(code: str, message: str) -> ApiError:
    if code == "UNAUTHENTICATED":
        return AuthError(message, 401)
    return ApiError(f"{code}: {message}", 400)


@pytest.mark.parametrize(
    ("body", "error", "status"),
    [
        (
            {"errors": [{"message": "no", "extensions": {"code": "UNAUTHENTICATED"}}]},
            AuthError,
            401,
        ),
        ({"errors": [{"message": "bad"}]}, ApiError, 400),
        ({"data": None}, ApiError, None),
    ],
)
def test_graphql_errors_go_through_the_client_mapping(body, error, status):
    with pytest.raises(error) as raised:
        _http.graphql_data(httpx.Response(200, json=body), "q", _refusal)
    assert raised.value.status == status


def test_graphql_data_is_returned():
    answer = httpx.Response(200, json={"data": {"x": 1}})
    assert _http.graphql_data(answer, "q", _refusal) == {"x": 1}


def test_poll_stops_at_the_first_answer_and_gives_up_after_its_tries():
    calls: list[int] = []

    async def soon():
        calls.append(1)
        return "done" if len(calls) == 3 else None

    assert asyncio.run(_http.poll(soon, 5, 0)) == "done" and len(calls) == 3

    async def never():
        return None

    assert asyncio.run(_http.poll(never, 2, 0)) is None


def test_before_send_turns_unclear_failures_into_not_sent():
    request = httpx.Request("GET", "https://example.invalid/")
    for unclear in (
        httpx.ReadTimeout("slow", request=request),
        ApiError("boom", None),
        ApiError("server", 502),
    ):
        with pytest.raises(NotSent), _http.before_send("lookup"):
            raise unclear
    # A refusal keeps its meaning: auth stays auth, a 4xx stays a 4xx.
    with pytest.raises(AuthError), _http.before_send("lookup"):
        raise AuthError("no", 401)
    with pytest.raises(ApiError) as refused, _http.before_send("lookup"):
        raise ApiError("no", 422)
    assert not isinstance(refused.value, NotSent)


def test_private_json_is_created_owner_only(tmp_path):
    path = tmp_path / "tokens" / "t.json"
    old = os.umask(0)
    try:
        write_private_json(path, {"a": 1})
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(path).st_mode) == PRIVATE_FILE_MODE
    # A leftover temp file with a wider mode is narrowed before it is written.
    tmp = path.with_suffix(".tmp")
    tmp.write_text("{}")
    os.chmod(tmp, 0o644)
    write_private_json(path, {"a": 2})
    assert stat.S_IMODE(os.stat(path).st_mode) == PRIVATE_FILE_MODE


def test_logging_keeps_httpx_request_lines_out():
    configure_logging()
    for name in ("httpx", "httpcore"):
        assert logging.getLogger(name).getEffectiveLevel() == logging.WARNING
