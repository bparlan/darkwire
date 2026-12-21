"""The plumbing the API clients share (``apis/_http.py``)."""

from __future__ import annotations

import asyncio
import logging
import os
import stat

import httpx
import pytest

from autonomedia.apis import ApiError, AuthError, NotSent, _http, check_json
from autonomedia.apis.token_store import (
    PRIVATE_FILE_MODE,
    read_private_json,
    update_private_json,
    write_private_json,
)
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
    # A leftover file at the old fixed temp name is never reused or widened.
    tmp = path.with_suffix(".tmp")
    tmp.write_text("{}")
    os.chmod(tmp, 0o644)
    write_private_json(path, {"a": 2})
    assert stat.S_IMODE(os.stat(path).st_mode) == PRIVATE_FILE_MODE
    assert sorted(p.name for p in path.parent.iterdir()) == ["t.json", "t.tmp"]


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


# --- audit v3.0 B2 / B6: cross-process renewal lock, locked read-merge-write --------
def _hold(path):
    """Lock ``path`` through a separate descriptor, as another process would."""
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def test_renewal_waits_for_another_process_without_blocking_the_loop():
    fd = _hold(_http.renewal_lock_path("lens"))
    order: list[str] = []

    async def scenario() -> int:
        ticks = 0

        async def ticker() -> None:
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.01)

        async def renew() -> None:
            async with _http.renewal_lock("lens"):
                order.append("renewed")

        def release() -> None:
            order.append("released")
            os.close(fd)

        tick = asyncio.create_task(ticker())
        asyncio.get_running_loop().call_later(0.15, release)
        await renew()
        tick.cancel()
        return ticks

    ticks = asyncio.run(scenario())
    assert order == ["released", "renewed"]
    assert ticks >= 5  # the loop kept running while the renewal waited


def test_renewal_gives_up_when_another_process_holds_the_lock(monkeypatch):
    monkeypatch.setattr(_http, "RENEWAL_LOCK_TIMEOUT_SECONDS", 0.1)
    fd = _hold(_http.renewal_lock_path("bluesky"))
    try:

        async def renew() -> None:
            async with _http.renewal_lock("bluesky"):
                raise AssertionError("must not get the lock")

        with pytest.raises(ApiError, match="another process"):
            asyncio.run(renew())
    finally:
        os.close(fd)


def test_renewal_lock_is_exclusive_across_processes(tmp_path):
    import subprocess
    import sys

    path = _http.renewal_lock_path("lens")
    path.parent.mkdir(parents=True, exist_ok=True)
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import fcntl, os, sys, time\n"
            "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
            "fcntl.flock(fd, fcntl.LOCK_EX)\n"
            "print('locked', flush=True)\n"
            "time.sleep(0.3)\n",
            str(path),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"

        async def renew() -> float:
            started = asyncio.get_running_loop().time()
            async with _http.renewal_lock("lens"):
                return asyncio.get_running_loop().time() - started

        assert asyncio.run(renew()) >= 0.1  # waited for the other process
    finally:
        holder.communicate(timeout=10)  # waits and closes the pipe


def test_concurrent_updates_never_lose_a_change(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    path = tmp_path / "tokens" / "flows.json"

    def add(n: int) -> None:
        update_private_json(path, lambda current: {**current, str(n): n})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(add, range(40)))

    assert read_private_json(path) == {str(n): n for n in range(40)}
    leftovers = [p.name for p in path.parent.iterdir() if p.suffix == ".tmp"]
    assert leftovers == []
