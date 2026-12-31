"""M28S1: connect flows for Lens, Farcaster and Mastodon (APIs mocked)."""

from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from eth_account import Account
from eth_account.messages import encode_defunct

from autonomedia import actions
from autonomedia.actions import ActionError
from autonomedia.apis import lens
from autonomedia.connect import flows
from autonomedia.core.config import settings
from autonomedia.core.database import close_connection, init_db

TEST_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
WALLET = Account.from_key(TEST_KEY)
LENS_ACCOUNT = "0x1111111111111111111111111111111111111111"
PUBLIC_KEY = "0x" + "ab" * 32


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "connect.db"))
    init_db()
    try:
        yield
    finally:
        close_connection()


def _jwt(exp: float) -> str:
    import base64

    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'exp': int(exp)})}.sig"


def _run(coro):
    return asyncio.run(coro)


# --- Lens ------------------------------------------------------------------------
def _lens_transport(seen: list[httpx.Request], sponsored: bool = True):
    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        query = json.loads(request.content)["query"]
        name = query.split("(")[0].split("{")[0].split()[-1]
        answers = {
            "Accounts": {
                "accountsAvailable": {
                    "items": [
                        {
                            "__typename": "AccountManaged",
                            "account": {
                                "address": LENS_ACCOUNT,
                                "owner": "0x" + "2" * 40,
                                "username": {"localName": "me"},
                            },
                        }
                    ]
                }
            },
            "Me": {
                "me": {
                    "isSignless": True,
                    "isSponsored": sponsored,
                    "loggedInAs": {
                        "account": {
                            "address": LENS_ACCOUNT,
                            "username": {"localName": "me"},
                        }
                    },
                }
            },
            "Challenge": {"challenge": {"id": "c-1", "text": "Sign in to Lens"}},
            "Authenticate": {
                "authenticate": {
                    "__typename": "AuthenticationTokens",
                    "accessToken": _jwt(time.time() + 600),
                    "refreshToken": "r-1",
                    "idToken": "i-1",
                }
            },
        }
        return httpx.Response(200, json={"data": answers[name]})

    return httpx.MockTransport(route)


def _sign_message(text: str) -> str:
    signed = Account.sign_message(encode_defunct(text=text), private_key=WALLET.key)
    return "0x" + signed.signature.hex().removeprefix("0x")


def test_lens_wallet_flow_signs_in_without_a_secret(db):
    seen: list[httpx.Request] = []
    transport = _lens_transport(seen)

    step = _run(
        flows.start("lens", "wallet", {"address": WALLET.address}, transport=transport)
    )
    assert step["step"] == flows.SIGN_MESSAGE
    assert step["message"] == "Sign in to Lens"

    done = _run(
        flows.finish(
            step["flow_id"],
            {"signature": _sign_message(step["message"])},
            transport=transport,
        )
    )

    assert done["connected"] is True
    assert lens.read_store()["refresh_token"] == "r-1"
    assert flows._pending() == {}  # the finished flow is gone


@pytest.mark.parametrize("sponsored", [True, False])
def test_a_lens_sign_in_says_whether_it_can_post(db, sponsored):
    from autonomedia.core import sessions

    transport = _lens_transport([], sponsored)
    step = _run(
        flows.start("lens", "wallet", {"address": WALLET.address}, transport=transport)
    )
    signature = _sign_message(step["message"])
    done = _run(
        flows.finish(step["flow_id"], {"signature": signature}, transport=transport)
    )

    assert done["connected"] is True and done["can_post"] is sponsored
    state = sessions.session_state("lens")
    if sponsored:
        assert done["detail"] == "signed in to @me"
        assert state["status"] == sessions.GREEN
    else:
        assert "cannot post" in done["detail"]
        # The card shows Lens's reason, not "refused the credentials".
        assert "posts are not sponsored" in state["reason"]


def test_lens_refuses_a_signature_from_another_wallet(db):
    transport = _lens_transport([])
    step = _run(
        flows.start("lens", "wallet", {"address": WALLET.address}, transport=transport)
    )
    other = Account.create()
    bad = Account.sign_message(
        encode_defunct(text=step["message"]), private_key=other.key
    )

    with pytest.raises(ActionError, match="not") as caught:
        _run(
            flows.finish(
                step["flow_id"],
                {"signature": "0x" + bad.signature.hex()},
                transport=transport,
            )
        )

    assert caught.value.code == "invalid"
    assert lens.read_store() == {}


# --- Farcaster -------------------------------------------------------------------
def _neynar_transport(seen: list[httpx.Request]):
    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith("/signer/signed_key/"):
            return httpx.Response(
                200,
                json={
                    "signer_uuid": "s-1",
                    "status": "pending_approval",
                    "signer_approval_url": "farcaster://signed-key-request?token=t",
                },
            )
        if path.endswith("/signer/"):
            return httpx.Response(
                200, json={"signer_uuid": "s-1", "public_key": PUBLIC_KEY}
            )
        if path.endswith("/user/bulk/"):
            return httpx.Response(
                200,
                json={
                    "users": [
                        {"fid": 42, "username": "me", "custody_address": WALLET.address}
                    ]
                },
            )
        return httpx.Response(404, json={"message": "not found"})

    return httpx.MockTransport(route)


def test_farcaster_wallet_flow_registers_a_signer_and_shows_a_qr(db, monkeypatch):
    monkeypatch.setenv("NEYNAR_API_KEY", "nk")
    monkeypatch.delenv("NEYNAR_SIGNER_UUID", raising=False)
    seen: list[httpx.Request] = []
    transport = _neynar_transport(seen)

    step = _run(flows.start("farcaster", "wallet", {"fid": "42"}, transport=transport))
    assert step["step"] == flows.SIGN_TYPED_DATA
    typed = step["typed_data"]
    signed = Account.sign_typed_data(WALLET.key, full_message=typed)
    signature = "0x" + signed.signature.hex().removeprefix("0x")

    done = _run(
        flows.finish(step["flow_id"], {"signature": signature}, transport=transport)
    )

    assert done["approval_url"].startswith("farcaster://")
    assert done["qr_svg"].startswith("<svg")
    registered = json.loads(seen[-1].content)
    assert registered["signature"] == signature
    assert settings.neynar_signer_uuid == "s-1"  # stored, used without .env


def test_the_wallet_signature_matches_the_phrase_signature(db):
    """The typed data the wallet signs is the same request the CLI signs."""
    from autonomedia.apis import farcaster

    deadline = 1_900_000_000
    typed = flows.farcaster_typed_data(42, PUBLIC_KEY, deadline)
    from_wallet = Account.sign_typed_data(WALLET.key, full_message=typed)
    domain = farcaster.EIP712_DOMAIN
    from_cli = Account.sign_typed_data(
        WALLET.key,
        domain_data=domain,
        message_types=farcaster.EIP712_TYPES,
        message_data={
            "requestFid": 42,
            "key": bytes.fromhex(PUBLIC_KEY[2:]),
            "deadline": deadline,
        },
    )
    assert from_wallet.signature == from_cli.signature


def test_farcaster_refuses_a_signature_not_from_custody(db, monkeypatch):
    monkeypatch.setenv("NEYNAR_API_KEY", "nk")
    seen: list[httpx.Request] = []
    transport = _neynar_transport(seen)
    step = _run(flows.start("farcaster", "wallet", {"fid": "42"}, transport=transport))
    other = Account.create()
    bad = Account.sign_typed_data(other.key, full_message=step["typed_data"])

    with pytest.raises(ActionError, match="custody"):
        _run(
            flows.finish(
                step["flow_id"],
                {"signature": "0x" + bad.signature.hex()},
                transport=transport,
            )
        )
    assert not any(r.url.path.endswith("/signed_key/") for r in seen)


def test_farcaster_needs_a_neynar_key(db, monkeypatch):
    monkeypatch.delenv("NEYNAR_API_KEY", raising=False)
    with pytest.raises(ActionError, match="NEYNAR_API_KEY"):
        _run(
            flows.start(
                "farcaster", "wallet", {"fid": "42"}, transport=_neynar_transport([])
            )
        )


# --- Mastodon --------------------------------------------------------------------
def _mastodon_transport(seen: list[httpx.Request], *, code_ok: bool = True):
    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/api/v1/apps":
            return httpx.Response(200, json={"client_id": "cid", "client_secret": "cs"})
        if path == "/oauth/token":
            if not code_ok:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "tok-1"})
        if path == "/api/v1/accounts/verify_credentials":
            return httpx.Response(200, json={"acct": "me"})
        return httpx.Response(404)

    return httpx.MockTransport(route)


def test_mastodon_oauth_flow_stores_a_token_the_client_uses(db, monkeypatch):
    monkeypatch.delenv("MASTODON_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("MASTODON_URL", raising=False)
    seen: list[httpx.Request] = []
    transport = _mastodon_transport(seen)

    step = _run(
        flows.start(
            "mastodon",
            "oauth",
            {"instance": "https://example.social/"},
            transport=transport,
        )
    )
    assert step["step"] == flows.OPEN_URL
    query = parse_qs(urlparse(step["url"]).query)
    assert query["client_id"] == ["cid"] and query["response_type"] == ["code"]
    assert urlparse(step["url"]).netloc == "example.social"

    done = _run(flows.finish(step["flow_id"], {"code": "abc"}, transport=transport))

    assert done["connected"] is True and "@me" in done["detail"]
    assert settings.mastodon_access_token == "tok-1"
    assert settings.platform_url("mastodon") == "https://example.social"


def test_an_env_token_wins_over_a_stored_one(db, monkeypatch):
    flows.store_credential("mastodon", instance="example.social", access_token="stored")
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "from-env")
    assert settings.mastodon_access_token == "from-env"


def test_mastodon_refuses_a_private_instance_and_a_bad_code(db):
    with pytest.raises(ActionError, match="localhost") as caught:
        _run(
            flows.start(
                "mastodon",
                "oauth",
                {"instance": "localhost"},
                transport=_mastodon_transport([]),
            )
        )
    assert caught.value.code == "invalid"

    transport = _mastodon_transport([], code_ok=False)
    step = _run(
        flows.start(
            "mastodon", "oauth", {"instance": "example.social"}, transport=transport
        )
    )
    with pytest.raises(ActionError, match="refused"):
        _run(flows.finish(step["flow_id"], {"code": "bad"}, transport=transport))
    assert settings.stored_credential("mastodon", "access_token") == ""


# --- flows, status, actions -------------------------------------------------------
def test_an_expired_or_unknown_flow_is_not_found(db, monkeypatch):
    transport = _mastodon_transport([])
    step = _run(
        flows.start(
            "mastodon", "oauth", {"instance": "example.social"}, transport=transport
        )
    )
    later = time.time() + flows.FLOW_TTL_SECONDS + 1
    monkeypatch.setattr(flows.time, "time", lambda: later)

    with pytest.raises(ActionError) as caught:
        _run(flows.finish(step["flow_id"], {"code": "abc"}, transport=transport))
    assert caught.value.code == "not_found"


def test_a_platform_without_the_method_is_invalid(db):
    with pytest.raises(ActionError, match="no connect method"):
        _run(flows.start("x", "wallet", {}))


def test_the_flow_file_is_private(db):
    transport = _mastodon_transport([])
    _run(
        flows.start(
            "mastodon", "oauth", {"instance": "example.social"}, transport=transport
        )
    )
    mode = flows._flows_path().stat().st_mode & 0o777
    assert mode == 0o600


def test_status_reports_every_platform_and_agents_may_read_it(db):
    result = actions.run("connect.status", {}, origin="agent")
    rows = {row["platform"]: row for row in result["platforms"]}
    from autonomedia.core.config import CONNECTABLE_PLATFORMS

    assert set(rows) == set(CONNECTABLE_PLATFORMS)
    assert rows["mastodon"]["methods"] == ["oauth"]
    for row in rows.values():
        assert set(row) == {
            "platform",
            "label",
            "transport",
            "connected",
            "source",
            "missing",
            "api_ready",
            "methods",
            "unset",
        }


def test_status_names_the_env_settings_a_flow_still_needs(db, monkeypatch):
    monkeypatch.setenv("THREADS_APP_ID", "app-1")
    monkeypatch.delenv("THREADS_APP_SECRET", raising=False)

    assert flows.status("threads")[0]["unset"] == ["THREADS_APP_SECRET"]
    assert flows.status("mastodon")[0]["unset"] == []


def test_start_and_finish_are_refused_to_agents(db):
    for name, params in [
        ("connect.start", {"platform": "mastodon", "method": "oauth"}),
        ("connect.finish", {"flow_id": "x"}),
    ]:
        with pytest.raises(ActionError) as caught:
            actions.run(name, params, origin="agent")
        assert caught.value.code == "refused"


# --- Threads (M28S2) -------------------------------------------------------------
def _threads_transport(seen: list[httpx.Request], *, code_ok: bool = True):
    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/oauth/access_token":
            if not code_ok:
                return httpx.Response(400, json={"error": {"message": "bad code"}})
            return httpx.Response(200, json={"access_token": "short-1", "user_id": 7})
        if path == "/access_token":
            return httpx.Response(200, json={"access_token": "long-1", "expires_in": 5})
        if path == "/v1.0/me":
            return httpx.Response(200, json={"id": "7", "username": "me"})
        return httpx.Response(404)

    return httpx.MockTransport(route)


def _threads_env(monkeypatch):
    monkeypatch.setenv("THREADS_APP_ID", "app-1")
    monkeypatch.setenv("THREADS_APP_SECRET", "sec-1")
    monkeypatch.delenv("THREADS_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("THREADS_REDIRECT_URI", raising=False)


def test_threads_oauth_flow_stores_a_long_lived_token(db, monkeypatch):
    from autonomedia.apis import threads

    _threads_env(monkeypatch)
    seen: list[httpx.Request] = []
    transport = _threads_transport(seen)

    step = _run(
        flows.start(
            "threads",
            "oauth",
            {"redirect_uri": "https://example.org/cb"},
            transport=transport,
        )
    )
    query = parse_qs(urlparse(step["url"]).query)
    assert query["client_id"] == ["app-1"] and query["state"] == [step["flow_id"]]
    assert "threads_content_publish" in query["scope"][0]

    pasted = "https://example.org/cb?code=abc123#_"
    done = _run(flows.finish(step["flow_id"], {"code": pasted}, transport=transport))

    assert done["connected"] is True and "@me" in done["detail"]
    exchange = parse_qs(seen[0].content.decode())
    assert exchange["code"] == ["abc123"]
    assert exchange["redirect_uri"] == ["https://example.org/cb"]
    assert threads.stored_token() == "long-1"
    assert threads.CLIENT.missing() is None  # the stored token counts
    assert threads.current()["access_token"] == "long-1"


def test_threads_env_token_wins_over_the_connected_one(db, monkeypatch):
    from autonomedia.apis import threads

    _threads_env(monkeypatch)
    threads.save_connected_token("stored")
    monkeypatch.setenv("THREADS_ACCESS_TOKEN", "from-env")
    assert threads.current()["access_token"] == "from-env"


def test_threads_needs_the_app_and_an_https_redirect(db, monkeypatch):
    monkeypatch.delenv("THREADS_APP_ID", raising=False)
    with pytest.raises(ActionError, match="THREADS_APP_ID"):
        _run(flows.start("threads", "oauth", {}, transport=_threads_transport([])))

    _threads_env(monkeypatch)
    with pytest.raises(ActionError, match="redirect_uri"):
        _run(
            flows.start(
                "threads",
                "oauth",
                {"redirect_uri": "http://x"},
                transport=_threads_transport([]),
            )
        )


def test_threads_refuses_a_bad_code_and_stores_nothing(db, monkeypatch):
    from autonomedia.apis import threads

    _threads_env(monkeypatch)
    transport = _threads_transport([], code_ok=False)
    step = _run(
        flows.start(
            "threads",
            "oauth",
            {"redirect_uri": "https://example.org/cb"},
            transport=transport,
        )
    )
    with pytest.raises(ActionError, match="refused"):
        _run(flows.finish(step["flow_id"], {"code": "nope"}, transport=transport))
    assert threads.stored_token() == ""


@pytest.mark.parametrize(
    ("pasted", "code"),
    [
        ("abc", "abc"),
        ("abc#_", "abc"),
        ("https://example.org/cb?code=xyz#_", "xyz"),
        ("https://example.org/cb?state=s&code=xyz", "xyz"),
    ],
)
def test_threads_code_takes_the_code_or_the_redirected_address(pasted, code):
    assert flows.threads_code(pasted) == code


def test_a_threads_address_from_another_flow_is_refused(db, monkeypatch):
    # Audit v3.0 C8: the state sent to Meta is the flow id and is checked back.
    from autonomedia.apis import threads

    _threads_env(monkeypatch)
    seen: list[httpx.Request] = []
    transport = _threads_transport(seen)
    step = _run(
        flows.start(
            "threads",
            "oauth",
            {"redirect_uri": "https://example.org/cb"},
            transport=transport,
        )
    )
    planted = "https://example.org/cb?code=abc123&state=someone-else#_"
    with pytest.raises(ActionError, match="another connect flow"):
        _run(flows.finish(step["flow_id"], {"code": planted}, transport=transport))
    assert seen == [] and threads.stored_token() == ""

    matching = f"https://example.org/cb?code=abc123&state={step['flow_id']}#_"
    done = _run(flows.finish(step["flow_id"], {"code": matching}, transport=transport))
    assert done["connected"] is True


# --- audit v3.0 D5: platform errors during connect --------------------------------
def test_a_platform_refusal_during_connect_is_an_action_error(db):
    def route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": "Validation failed"})

    with pytest.raises(ActionError) as caught:
        _run(
            flows.start(
                "mastodon",
                "oauth",
                {"instance": "example.social"},
                transport=httpx.MockTransport(route),
            )
        )
    assert caught.value.code == "conflict"
    assert "Mastodon app registration" in caught.value.message


def test_a_lost_connection_during_connect_names_only_the_error_type(db):
    secret_url = "https://example.social/oauth/token?access_token=SECRET"

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/apps":
            return httpx.Response(200, json={"client_id": "cid", "client_secret": "cs"})
        raise httpx.ConnectTimeout(f"timed out reaching {secret_url}", request=request)

    transport = httpx.MockTransport(route)
    step = _run(
        flows.start(
            "mastodon", "oauth", {"instance": "example.social"}, transport=transport
        )
    )
    with pytest.raises(ActionError) as caught:
        _run(flows.finish(step["flow_id"], {"code": "abc"}, transport=transport))
    assert caught.value.code == "conflict"
    assert "ConnectTimeout" in caught.value.message
    assert "SECRET" not in caught.value.message + caught.value.hint
    # The flow stays, so the operator can try the same code again.
    assert step["flow_id"] in flows._pending()


def test_a_refused_lens_challenge_is_an_action_error(db):
    def route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    with pytest.raises(ActionError) as caught:
        _run(
            flows.start(
                "lens",
                "wallet",
                {"address": WALLET.address},
                transport=httpx.MockTransport(route),
            )
        )
    assert caught.value.code == "conflict"


def test_the_connect_route_answers_409_not_500_for_a_platform_error(db, monkeypatch):
    from fastapi.testclient import TestClient

    from autonomedia import apis
    from autonomedia.web.app import app

    def route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": "Validation failed"})

    monkeypatch.setattr(
        apis,
        "http_client",
        lambda transport=None: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )
    with TestClient(app) as client:
        answer = client.post(
            "/api/connect/start",
            json={"platform": "mastodon", "method": "oauth", "instance": "x.social"},
        )
    assert answer.status_code == 409
    assert "Mastodon app registration" in answer.json()["detail"]["message"]


# --- audit v3.0 B6: pending flows and credential files -----------------------------
def test_expired_flows_are_pruned_when_read(db, monkeypatch):
    transport = _mastodon_transport([])
    _run(
        flows.start(
            "mastodon", "oauth", {"instance": "example.social"}, transport=transport
        )
    )
    later = time.time() + flows.FLOW_TTL_SECONDS + 1
    monkeypatch.setattr(flows.time, "time", lambda: later)

    assert flows._pending() == {}
    # The client secret is gone from the file, not only hidden.
    assert "cs" not in flows._flows_path().read_text()


def test_concurrent_flows_and_credentials_are_all_kept(db):
    from concurrent.futures import ThreadPoolExecutor

    def start(n: int) -> str:
        return flows._new_flow("mastodon", "oauth", {"n": n})["flow_id"]

    def store(n: int) -> None:
        flows.store_credential("farcaster", **{f"k{n}": n})

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(start, range(20)))
        list(pool.map(store, range(20)))

    assert set(flows._pending()) == set(ids)
    stored = json.loads(flows.credential_path("farcaster").read_text())
    assert stored == {f"k{n}": n for n in range(20)}


# --- audit v3.0 C2: connect.forget --------------------------------------------------
def test_forget_deletes_the_stored_credential_and_pending_flows(db, monkeypatch):
    monkeypatch.delenv("MASTODON_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("MASTODON_URL", raising=False)
    _api_platforms(["mastodon"])
    flows.store_credential("mastodon", instance="example.social", access_token="tok")
    flow_id = flows._new_flow("mastodon", "oauth", {"client_secret": "cs"})["flow_id"]
    other = flows._new_flow("lens", "wallet", {})["flow_id"]
    assert settings.mastodon_access_token == "tok"

    result = actions.run("connect.forget", {"platform": "mastodon"}, origin="operator")

    assert result["removed"] is True and result["still_connected"] is False
    assert not flows.credential_path("mastodon").exists()
    assert settings.mastodon_access_token == ""
    assert set(flows._pending()) == {other} and flow_id not in flows._pending()
    again = actions.run("connect.forget", {"platform": "mastodon"}, origin="operator")
    assert again["removed"] is False


def test_forget_says_when_env_still_connects_the_platform(db, monkeypatch):
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "from-env")
    monkeypatch.setenv("MASTODON_URL", "https://example.social")
    _api_platforms(["mastodon"])
    flows.store_credential("mastodon", instance="example.social", access_token="tok")

    result = flows.forget("mastodon")

    assert result["removed"] is True
    assert result["still_connected"] is True and ".env" in result["detail"]


def test_forget_is_refused_to_agents_and_checks_the_platform(db):
    with pytest.raises(ActionError) as caught:
        actions.run("connect.forget", {"platform": "mastodon"}, origin="agent")
    assert caught.value.code == "refused"
    with pytest.raises(ActionError) as caught:
        actions.run("connect.forget", {"platform": "myspace"}, origin="operator")
    assert caught.value.code == "invalid"


def _api_platforms(names: list[str]) -> None:
    from autonomedia.core.config import registry

    registry.save({"api_platforms": names})


# --- first-run fixes (2026-12-22) ---------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        "@siyah@mastodon.social",
        "siyah@mastodon.social",
        "http://mastodon.social/@siyah/",
        "https://Mastodon.social/@siyah?x=1",
        "mastodon.social/@siyah",
        " mastodon.social ",
    ],
)
def test_mastodon_takes_a_handle_a_profile_address_or_a_server(raw):
    assert flows.mastodon_server(raw) == "mastodon.social"


@pytest.mark.parametrize(
    "raw",
    [
        "siyah",
        "@siyah",
        "@me@localhost",
        "@me@127.0.0.1",
        "https://mastodon.social:8443/@me",
        "https://mastodon.social@10.0.0.1/",
        "@me@bad host.social",
    ],
)
def test_mastodon_refuses_what_names_no_public_server(raw):
    with pytest.raises(ActionError) as caught:
        flows.mastodon_server(raw)
    assert caught.value.code == "invalid"
    assert "@you@mastodon.social" in caught.value.hint


OTHER_ACCOUNT = "0x3333333333333333333333333333333333333333"


def _two_accounts(monkeypatch):
    async def accounts(_client, _owner):
        return [
            {"address": OTHER_ACCOUNT, "owner": "", "handle": "@peace", "owned": True},
            {"address": LENS_ACCOUNT, "owner": "", "handle": "@me", "owned": False},
        ]

    monkeypatch.setattr(lens, "accounts", accounts)


def test_a_wallet_with_several_lens_accounts_offers_a_choice(db, monkeypatch):
    _two_accounts(monkeypatch)
    transport = _lens_transport([])
    given = {"address": WALLET.address}

    choice = _run(flows.start("lens", "wallet", given, transport=transport))

    assert choice["step"] == flows.CHOOSE_ACCOUNT
    assert [a["handle"] for a in choice["accounts"]] == ["@peace", "@me"]
    assert flows._pending() == {}

    for account in (LENS_ACCOUNT, "@me"):
        step = _run(
            flows.start(
                "lens", "wallet", {**given, "account": account}, transport=transport
            )
        )
        assert step["step"] == flows.SIGN_MESSAGE and step["account"] == "@me"

    with pytest.raises(ActionError, match="no Lens account @nobody"):
        _run(
            flows.start(
                "lens", "wallet", {**given, "account": "@nobody"}, transport=transport
            )
        )


def test_flow_state_follows_a_flow_and_keeps_no_secret(db):
    refused = _mastodon_transport([], code_ok=False)
    step = _run(
        flows.start(
            "mastodon", "oauth", {"instance": "example.social"}, transport=refused
        )
    )
    flow_id = step["flow_id"]

    def state() -> dict:
        return actions.run("connect.flow", {"flow_id": flow_id}, origin="operator")

    assert (state()["state"], state()["detail"]) == ("pending", "")
    with pytest.raises(ActionError):
        _run(flows.finish(flow_id, {"code": "bad"}, transport=refused))
    assert (state()["state"], state()["detail"]) == ("pending", "the code was refused")

    _run(flows.finish(flow_id, {"code": "ok"}, transport=_mastodon_transport([])))
    assert state()["state"] == "finished" and "@me" in state()["detail"]
    assert "client_secret" not in flows._flows_path().read_text()
    with pytest.raises(ActionError, match="already finished"):
        _run(flows.finish(flow_id, {"code": "ok"}, transport=refused))
    assert flows.flow_state("unknown")["state"] == "expired"
