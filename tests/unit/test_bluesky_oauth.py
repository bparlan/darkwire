"""M28S2: Bluesky atproto OAuth (PAR, PKCE, DPoP) against a mocked stack."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from autonomedia.actions import ActionError
from autonomedia.apis import atproto_oauth, bluesky
from autonomedia.connect import flows
from autonomedia.core.database import close_connection, init_db

HANDLE = "me.test"
DID = "did:plc:abc123"
PDS = "https://pds.test"
ISSUER = "https://auth.test"


@pytest.fixture
def db(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "bsky.db"))
    monkeypatch.delenv("BLUESKY_HANDLE", raising=False)
    monkeypatch.delenv("BLUESKY_APP_PASSWORD", raising=False)
    init_db()
    try:
        yield
    finally:
        close_connection()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def check_proof(
    proof: str, method: str, url: str, nonce: str | None, token: str | None
):
    """Verify a DPoP JWT as a server would; return its claims."""
    head_b64, claims_b64, sig_b64 = proof.split(".")
    header = json.loads(_unb64(head_b64))
    claims = json.loads(_unb64(claims_b64))
    assert header["typ"] == "dpop+jwt" and header["alg"] == "ES256"
    assert "d" not in header["jwk"]  # never the private key
    public = ec.EllipticCurvePublicNumbers(
        int.from_bytes(_unb64(header["jwk"]["x"]), "big"),
        int.from_bytes(_unb64(header["jwk"]["y"]), "big"),
        ec.SECP256R1(),
    ).public_key()
    raw = _unb64(sig_b64)
    der = encode_dss_signature(
        int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
    )
    public.verify(der, f"{head_b64}.{claims_b64}".encode(), ec.ECDSA(hashes.SHA256()))
    assert claims["htm"] == method and claims["htu"] == url
    assert claims.get("nonce") == nonce
    if token is None:
        assert "ath" not in claims
    else:
        ath = base64.urlsafe_b64encode(hashlib.sha256(token.encode()).digest()).rstrip(
            b"="
        )
        assert claims["ath"] == ath.decode()
    return claims


class Stack:
    """Bluesky's handle API, PLC, the PDS and its authorization server."""

    def __init__(self, *, sub: str = DID, scope: str = atproto_oauth.SCOPE) -> None:
        self.sub = sub
        self.scope = scope
        self.seen: list[httpx.Request] = []
        self.as_nonce = "as-n1"
        self.pds_nonce = "pds-n1"
        self.records: list[dict] = []
        self.token_calls: list[dict] = []
        self.access = "access-1"

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.route)

    def route(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        url = str(request.url).split("?")[0]
        if url == f"{atproto_oauth.PUBLIC_API}/xrpc/com.atproto.identity.resolveHandle":
            return httpx.Response(200, json={"did": DID})
        if url == f"{atproto_oauth.PLC_DIRECTORY}/{DID}":
            return httpx.Response(
                200,
                json={
                    "id": DID,
                    "alsoKnownAs": [f"at://{HANDLE}"],
                    "service": [
                        {
                            "id": "#atproto_pds",
                            "type": "AtprotoPersonalDataServer",
                            "serviceEndpoint": PDS,
                        }
                    ],
                },
            )
        if url == f"{PDS}/.well-known/oauth-protected-resource":
            return httpx.Response(200, json={"authorization_servers": [ISSUER]})
        if url == f"{ISSUER}/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "pushed_authorization_request_endpoint": f"{ISSUER}/par",
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                },
            )
        if url in (f"{ISSUER}/par", f"{ISSUER}/token"):
            return self._auth_server(request, url)
        if url.startswith(PDS):
            return self._pds(request, url)
        return httpx.Response(404)

    def _auth_server(self, request: httpx.Request, url: str) -> httpx.Response:
        claims = json.loads(_unb64(request.headers["DPoP"].split(".")[1]))
        if claims.get("nonce") != self.as_nonce:  # first: demand a nonce
            return httpx.Response(
                400,
                json={"error": "use_dpop_nonce"},
                headers={"DPoP-Nonce": self.as_nonce},
            )
        check_proof(request.headers["DPoP"], "POST", url, self.as_nonce, None)
        form = parse_qs(request.content.decode())
        if url.endswith("/par"):
            self.par = form
            return httpx.Response(
                201, json={"request_uri": "urn:req:1", "expires_in": 60}
            )
        self.token_calls.append(form)
        return httpx.Response(
            200,
            json={
                "access_token": self.access,
                "refresh_token": f"refresh-{len(self.token_calls)}",
                "token_type": "DPoP",
                "sub": self.sub,
                "scope": self.scope,
                "expires_in": 300,
            },
            headers={"DPoP-Nonce": self.as_nonce},
        )

    def _pds(self, request: httpx.Request, url: str) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        assert auth.startswith("DPoP ")
        token = auth.removeprefix("DPoP ")
        claims = json.loads(_unb64(request.headers["DPoP"].split(".")[1]))
        if claims.get("nonce") != self.pds_nonce:
            return httpx.Response(
                401,
                json={"error": "use_dpop_nonce"},
                headers={
                    "WWW-Authenticate": 'DPoP error="use_dpop_nonce"',
                    "DPoP-Nonce": self.pds_nonce,
                },
            )
        check_proof(request.headers["DPoP"], request.method, url, self.pds_nonce, token)
        if url.endswith("createRecord"):
            body = json.loads(request.content)
            self.records.append(body)
            return httpx.Response(
                200, json={"uri": f"at://{DID}/app.bsky.feed.post/rk1", "cid": "c1"}
            )
        if url.endswith("getSession"):
            return httpx.Response(200, json={"did": DID, "handle": HANDLE})
        return httpx.Response(404)


def _connect(stack: Stack) -> dict:
    transport = stack.transport()
    step = asyncio.run(
        flows.start("bluesky", "oauth", {"handle": HANDLE}, transport=transport)
    )
    query = parse_qs(urlparse(step["url"]).query)
    assert query["request_uri"] == ["urn:req:1"]
    redirected = (
        f"{atproto_oauth.redirect_uri()}?code=c0de&state={step['flow_id']}&iss={ISSUER}"
    )
    done = asyncio.run(
        flows.finish(step["flow_id"], {"code": redirected}, transport=transport)
    )
    return {"step": step, "done": done}


def test_the_loopback_client_id_carries_redirect_and_scope():
    cid = atproto_oauth.client_id("http://127.0.0.1:8000/connect/callback/bluesky")
    parsed = urlparse(cid)
    assert (parsed.scheme, parsed.netloc, parsed.path) == ("http", "localhost", "")
    query = parse_qs(parsed.query)
    assert query["scope"] == ["atproto transition:generic"]
    assert query["redirect_uri"] == ["http://127.0.0.1:8000/connect/callback/bluesky"]


def test_oauth_flow_pushes_with_pkce_and_stores_a_dpop_session(db):
    stack = Stack()
    result = _connect(stack)

    assert result["done"]["connected"] is True
    par = stack.par
    assert par["code_challenge_method"] == ["S256"] and par["login_hint"] == [HANDLE]
    assert par["state"] == [result["step"]["flow_id"]]
    token_form = stack.token_calls[0]
    verifier = token_form["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    assert par["code_challenge"] == [challenge.rstrip(b"=").decode()]
    session = atproto_oauth.read_session()
    assert session["did"] == DID and session["pds"] == PDS
    assert bluesky.CLIENT.missing() is None  # no app password needed


def test_posting_uses_dpop_with_the_pds_nonce_and_token_binding(db):
    stack = Stack()
    _connect(stack)

    posted = asyncio.run(
        bluesky.CLIENT.publish(
            httpx.AsyncClient(transport=stack.transport()), "hi #tag", "k"
        )
    )

    assert posted.external_id.startswith(f"at://{DID}/")
    assert stack.records[0]["repo"] == DID
    assert atproto_oauth.read_session()["pds_nonce"] == stack.pds_nonce


def test_an_expired_token_is_refreshed_once_under_the_lock(db):
    stack = Stack()
    _connect(stack)
    session = atproto_oauth.read_session()
    atproto_oauth._write_session({**session, "expires_at": time.time() - 1})
    stack.access = "access-2"

    asyncio.run(bluesky.CLIENT.verify(httpx.AsyncClient(transport=stack.transport())))

    refresh = stack.token_calls[-1]
    assert refresh["grant_type"] == ["refresh_token"]
    assert refresh["refresh_token"] == ["refresh-1"]
    assert atproto_oauth.read_session()["access_token"] == "access-2"


def test_a_token_for_another_account_is_refused(db):
    stack = Stack(sub="did:plc:someoneelse")
    with pytest.raises(ActionError, match="another account"):
        _connect(stack)
    assert atproto_oauth.read_session() == {}


def test_an_answer_for_another_flow_or_issuer_is_refused(db):
    stack = Stack()
    transport = stack.transport()
    step = asyncio.run(
        flows.start("bluesky", "oauth", {"handle": HANDLE}, transport=transport)
    )
    wrong_state = f"{atproto_oauth.redirect_uri()}?code=c&state=other&iss={ISSUER}"
    with pytest.raises(ActionError, match="another connect flow"):
        asyncio.run(
            flows.finish(step["flow_id"], {"code": wrong_state}, transport=transport)
        )

    step = asyncio.run(
        flows.start("bluesky", "oauth", {"handle": HANDLE}, transport=transport)
    )
    wrong_iss = f"{atproto_oauth.redirect_uri()}?code=c&state={step['flow_id']}&iss=https://evil.test"
    with pytest.raises(ActionError, match="another authorization server"):
        asyncio.run(
            flows.finish(step["flow_id"], {"code": wrong_iss}, transport=transport)
        )


def test_an_app_password_wins_over_the_oauth_session(db, monkeypatch):
    stack = Stack()
    _connect(stack)
    monkeypatch.setenv("BLUESKY_HANDLE", "pw.test")
    monkeypatch.setenv("BLUESKY_APP_PASSWORD", "xxxx")
    assert bluesky.CLIENT._oauth() is False


def test_the_callback_page_finishes_the_flow(db, monkeypatch):
    from fastapi.testclient import TestClient

    from autonomedia.web.app import app

    calls: dict = {}

    async def fake_finish(flow_id, params, **_):
        calls.update(flow_id=flow_id, params=params)
        return {
            "platform": "bluesky",
            "connected": True,
            "detail": "connected as @me <b>",
        }

    monkeypatch.setattr(flows, "finish", fake_finish)
    page = TestClient(app).get(
        "/connect/callback/bluesky?code=c&state=f-1&iss=https://auth.test",
        headers={
            "Sec-Fetch-Site": "cross-site",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Dest": "document",
        },
    )

    assert page.status_code == 200
    assert "Bluesky connected" in page.text
    assert "&lt;b&gt;" in page.text  # escaped, never raw markup
    assert calls["flow_id"] == "f-1" and "code=c" in calls["params"]["code"]
