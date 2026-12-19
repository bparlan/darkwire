"""The plumbing the API clients share (``apis/_http.py``)."""

from __future__ import annotations

import asyncio
import logging
import os
import stat

import httpx
import pytest

from autonomedia.apis import ApiError, AuthError, NotSent, _http, check_json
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


# --- audit v2.0 ------------------------------------------------------------------
def test_before_send_turns_any_other_error_into_not_sent():
    """B17: an unreadable answer before the post request sent nothing."""
    with pytest.raises(NotSent), _http.before_send("lookup"):
        raise ValueError("not JSON")


def test_after_send_makes_every_failure_unclear():
    """A2: after the post request nothing is a definite refusal or 'not sent'."""
    request = httpx.Request("GET", "https://example.invalid/")
    for failure in (
        httpx.ConnectError("gone", request=request),
        AuthError("refused", 401),
        ApiError("limit", 429),
        NotSent("lookup", None),
        ValueError("odd"),
    ):
        with pytest.raises(ApiError) as raised, _http.after_send("status read"):
            raise failure
        assert type(raised.value) is ApiError and raised.value.status is None
        assert "after sending" in str(raised.value)
    unclear = ApiError("still sending", None)
    with pytest.raises(ApiError) as kept, _http.after_send("status read"):
        raise unclear
    assert kept.value is unclear


def test_check_json_reads_an_error_body_that_is_not_an_object():
    """B17: a list error body is shown, not crashed on."""
    with pytest.raises(ApiError) as raised:
        check_json(httpx.Response(400, json=["bad", "input"]), "post")
    assert raised.value.status == 400 and "bad" in str(raised.value)


def test_mutation_errors_beside_a_result_are_not_a_refusal():
    """A5: the mutation ran; its result is returned."""
    answer = httpx.Response(
        200,
        json={"data": {"post": {"hash": "0x1"}}, "errors": [{"message": "field"}]},
    )
    data = _http.graphql_data(answer, "q", _refusal, mutation="post")
    assert data == {"post": {"hash": "0x1"}}
    with pytest.raises(ApiError):  # a null result is still the refusal
        _http.graphql_data(
            httpx.Response(
                200, json={"data": {"post": None}, "errors": [{"message": "no"}]}
            ),
            "q",
            _refusal,
            mutation="post",
        )


def test_gather_limited_keeps_order_and_cancels_siblings_on_the_first_error():
    """B6: no read outlives the call that failed."""
    cancelled: list[int] = []
    running = {"now": 0, "most": 0}

    async def read(item: int) -> int:
        running["now"] += 1
        running["most"] = max(running["most"], running["now"])
        try:
            if item == 1:
                await asyncio.sleep(0)
                raise ValueError("bad id")
            await asyncio.sleep(10)
            return item
        except asyncio.CancelledError:
            cancelled.append(item)
            raise
        finally:
            running["now"] -= 1

    async def run() -> None:
        with pytest.raises(ValueError, match="bad id"):
            await _http.gather_limited(range(6), read, limit=3)
        assert running["now"] == 0

    asyncio.run(run())
    assert {0, 2} <= set(cancelled)  # running siblings were cancelled, not orphaned
    assert running["most"] <= 3  # the semaphore still bounds the reads

    async def fast(item: int) -> int:
        await asyncio.sleep(0.001 * (5 - item))
        return item * 10

    assert asyncio.run(_http.gather_limited(range(5), fast, limit=2)) == [
        0,
        10,
        20,
        30,
        40,
    ]
