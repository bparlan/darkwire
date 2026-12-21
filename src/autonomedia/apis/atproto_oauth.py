"""atproto OAuth for Bluesky: PAR, PKCE and DPoP-bound tokens (M28S2).

Darkwire is a *loopback* public client: its ``client_id`` is
``http://localhost?redirect_uri=...&scope=...`` (no hosted metadata), and the
authorization server sends the browser back to ``http://127.0.0.1:<port>/...``,
the operator's own app. Every request carries a DPoP proof (an ES256 JWT over
the method and URL, with the server's nonce), and requests to the PDS also bind
the access token (``ath``). Nonces are kept per server.

Flow: handle → DID → PDS → its authorization server (well-known metadata) →
pushed authorization request → the operator approves in the browser → the code
is exchanged for tokens; ``sub`` must be the DID resolved at the start, and
``iss`` the authorization server. Access tokens are short; the single-use
refresh token renews them under a lock.

Spec: https://atproto.com/specs/oauth (RFC 9449 for DPoP, RFC 9126 for PAR).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from autonomedia.apis import ApiError, AuthError, check
from autonomedia.apis._http import renewal_lock
from autonomedia.apis.token_store import (
    read_private_json,
    update_private_json,
    write_private_json,
)
from autonomedia.core.config import settings
from autonomedia.core.netutil import check_public_url, public_hostname

#: App-password-level access (the spec's transitional scope).
SCOPE = "atproto transition:generic"
PUBLIC_API = "https://public.api.bsky.app"
PLC_DIRECTORY = "https://plc.directory"
CALLBACK_PATH = "/connect/callback/bluesky"
#: Renew the access token this long before it expires.
REFRESH_MARGIN_SECONDS = 60


# --- small helpers ---------------------------------------------------------------
def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _int_bytes(value: int) -> bytes:
    return value.to_bytes(32, "big")


def store_path() -> Any:
    """The Bluesky OAuth session (0600, beside the database)."""
    return settings.db_path.parent / "api_tokens" / "bluesky.json"


def read_session() -> dict[str, Any]:
    """The stored OAuth session; empty when there is none."""
    return read_private_json(store_path())


def _write_session(data: dict[str, Any]) -> None:
    write_private_json(store_path(), data)


def _merge_session(
    fields: dict[str, Any], *, when: Callable[[dict[str, Any]], bool]
) -> None:
    """Merge ``fields`` into the session *as stored now*, if ``when`` accepts it.

    Never writes back a copy read before an await: another request may have
    renewed the session since, and its single-use refresh token must not be
    replaced with the spent one (audit v3.0 B1). A forgotten session (no file)
    stays forgotten.
    """

    def change(current: dict[str, Any]) -> dict[str, Any] | None:
        if not current.get("access_token") or not when(current):
            return None
        return {**current, **fields}

    update_private_json(store_path(), change)


def redirect_uri() -> str:
    """The loopback redirect back to the operator's app."""
    return f"http://127.0.0.1:{settings.port}{CALLBACK_PATH}"


def client_id(redirect: str | None = None) -> str:
    """The loopback ``client_id``: ``http://localhost`` plus redirect and scope."""
    query = urlencode(
        {"redirect_uri": redirect or redirect_uri(), "scope": SCOPE}, quote_via=quote
    )
    return f"http://localhost?{query}"


def pkce_pair() -> tuple[str, str]:
    """``(code_verifier, code_challenge)`` for S256."""
    verifier = secrets.token_urlsafe(48)
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


# --- DPoP --------------------------------------------------------------------------
def new_dpop_key() -> dict[str, str]:
    """A fresh P-256 key as a private JWK (kept in the session file)."""
    key = ec.generate_private_key(ec.SECP256R1())
    numbers = key.private_numbers()
    return {
        "kty": "EC",
        "crv": "P-256",
        "x": _b64url(_int_bytes(numbers.public_numbers.x)),
        "y": _b64url(_int_bytes(numbers.public_numbers.y)),
        "d": _b64url(_int_bytes(numbers.private_value)),
    }


def _private_key(jwk: dict[str, str]) -> ec.EllipticCurvePrivateKey:
    def num(name: str) -> int:
        padded = jwk[name] + "=" * (-len(jwk[name]) % 4)
        return int.from_bytes(base64.urlsafe_b64decode(padded), "big")

    public = ec.EllipticCurvePublicNumbers(num("x"), num("y"), ec.SECP256R1())
    return ec.EllipticCurvePrivateNumbers(num("d"), public).private_key()


def dpop_proof(
    jwk: dict[str, str],
    method: str,
    url: str,
    *,
    nonce: str | None = None,
    access_token: str | None = None,
) -> str:
    """One DPoP proof JWT (``typ dpop+jwt``, ES256) for ``method url``."""
    header = {
        "typ": "dpop+jwt",
        "alg": "ES256",
        "jwk": {k: jwk[k] for k in ("kty", "crv", "x", "y")},
    }
    claims: dict[str, Any] = {
        "jti": secrets.token_urlsafe(16),
        "htm": method.upper(),
        "htu": url.split("?", 1)[0].split("#", 1)[0],
        "iat": int(time.time()),
    }
    if nonce:
        claims["nonce"] = nonce
    if access_token:
        claims["ath"] = _b64url(hashlib.sha256(access_token.encode()).digest())
    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + _b64url(json.dumps(claims, separators=(",", ":")).encode())
    )
    der = _private_key(jwk).sign(signing_input.encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return f"{signing_input}.{_b64url(_int_bytes(r) + _int_bytes(s))}"


def _wants_nonce(response: httpx.Response) -> bool:
    if response.status_code not in (400, 401):
        return False
    if "use_dpop_nonce" in response.headers.get("WWW-Authenticate", ""):
        return True
    try:
        return bool(response.json().get("error") == "use_dpop_nonce")
    except ValueError:
        return False


async def _dpop_post(
    client: httpx.AsyncClient,
    url: str,
    form: dict[str, str],
    jwk: dict[str, str],
    nonce: str | None,
) -> tuple[httpx.Response, str | None]:
    """POST ``form`` with a DPoP proof; retry once with a server-given nonce."""
    for _attempt in range(2):
        response = await client.post(
            url, data=form, headers={"DPoP": dpop_proof(jwk, "POST", url, nonce=nonce)}
        )
        nonce = response.headers.get("DPoP-Nonce") or nonce
        if not _wants_nonce(response):
            break
    return response, nonce


# --- discovery -------------------------------------------------------------------
def _public_https(url: str, what: str) -> str:
    """``url`` when it is ``https://`` on a public host; refused otherwise.

    Discovery reads URLs from documents a handle's owner controls: a hostile
    one must not aim Darkwire's requests at the operator's own machine or
    network, nor turn the dialog's link into plain http (audit v3.0 C6).
    """
    if not url.lower().startswith("https://"):
        raise ApiError(f"Bluesky: the {what} is not an https URL", 400)
    try:
        check_public_url(url)
    except ValueError:
        raise ApiError(f"Bluesky: the {what} is not on a public host", 400) from None
    return url


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.scheme.lower(), parts.netloc.lower()


def _endpoint(meta: dict[str, Any], key: str, issuer: str) -> str:
    """An endpoint from the server metadata: https, public, on the issuer's origin."""
    url = _public_https(str(meta.get(key) or ""), key.replace("_", " "))
    if _origin(url) != _origin(issuer):
        raise AuthError(f"Bluesky: the {key.replace('_', ' ')} is on another origin")
    return url


async def resolve(client: httpx.AsyncClient, handle: str) -> dict[str, str]:
    """``{handle, did, pds, issuer, ...endpoints}`` for a Bluesky handle."""
    handle = handle.strip().lstrip("@").lower()
    answer = check(
        await client.get(
            f"{PUBLIC_API}/xrpc/com.atproto.identity.resolveHandle",
            params={"handle": handle},
        ),
        "Bluesky handle",
    )
    did = str(answer.get("did") or "")
    if did.startswith("did:plc:"):
        doc_url = f"{PLC_DIRECTORY}/{did}"
    elif did.startswith("did:web:"):
        try:
            host = public_hostname(did.removeprefix("did:web:"))
        except ValueError:
            raise ApiError(f"Bluesky handle: unsupported DID {did!r}", 400) from None
        doc_url = f"https://{host}/.well-known/did.json"
    else:
        raise ApiError(f"Bluesky handle: unsupported DID {did!r}", 400)
    doc = check(await client.get(doc_url), "Bluesky DID document")
    if f"at://{handle}" not in (doc.get("alsoKnownAs") or []):
        raise AuthError(f"Bluesky: the DID document does not claim {handle}")
    pds = next(
        (
            str(service.get("serviceEndpoint") or "").rstrip("/")
            for service in doc.get("service") or []
            if str(service.get("id") or "").endswith("#atproto_pds")
        ),
        "",
    )
    if not pds:
        raise ApiError("Bluesky: no PDS in the DID document", 400)
    _public_https(pds, "PDS")
    resource = check(
        await client.get(f"{pds}/.well-known/oauth-protected-resource"),
        "Bluesky protected resource",
    )
    servers = resource.get("authorization_servers") or []
    if not servers:
        raise ApiError("Bluesky: the PDS names no authorization server", 400)
    issuer = _public_https(str(servers[0]).rstrip("/"), "authorization server")
    meta = check(
        await client.get(f"{issuer}/.well-known/oauth-authorization-server"),
        "Bluesky authorization server",
    )
    if str(meta.get("issuer") or "").rstrip("/") != issuer:
        raise AuthError("Bluesky: the authorization server's issuer does not match")
    return {
        "handle": handle,
        "did": did,
        "pds": pds,
        "issuer": issuer,
        "par_endpoint": _endpoint(
            meta, "pushed_authorization_request_endpoint", issuer
        ),
        "authorization_endpoint": _endpoint(meta, "authorization_endpoint", issuer),
        "token_endpoint": _endpoint(meta, "token_endpoint", issuer),
    }


# --- authorize -------------------------------------------------------------------
async def begin(
    client: httpx.AsyncClient, handle: str, state: str
) -> tuple[str, dict[str, Any]]:
    """Push the authorization request; ``(authorize URL, private flow state)``."""
    found = await resolve(client, handle)
    jwk = new_dpop_key()
    verifier, challenge = pkce_pair()
    redirect = redirect_uri()
    cid = client_id(redirect)
    response, nonce = await _dpop_post(
        client,
        found["par_endpoint"],
        {
            "client_id": cid,
            "response_type": "code",
            "redirect_uri": redirect,
            "scope": SCOPE,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "login_hint": found["handle"],
        },
        jwk,
        None,
    )
    request_uri = str(
        check(response, "Bluesky authorization request").get("request_uri") or ""
    )
    if not request_uri:
        raise ApiError("Bluesky: no request_uri in the answer", None)
    url = f"{found['authorization_endpoint']}?" + urlencode(
        {"client_id": cid, "request_uri": request_uri}
    )
    private = {
        **found,
        "client_id": cid,
        "redirect_uri": redirect,
        "code_verifier": verifier,
        "dpop_jwk": jwk,
        "as_nonce": nonce or "",
    }
    return url, private


async def complete(
    client: httpx.AsyncClient, private: dict[str, Any], code: str, iss: str | None
) -> dict[str, Any]:
    """Exchange the code; check ``iss`` and ``sub``; store and return the session."""
    if iss is not None and iss.rstrip("/") != private["issuer"]:
        raise AuthError("Bluesky: the answer came from another authorization server")
    response, nonce = await _dpop_post(
        client,
        private["token_endpoint"],
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": private["redirect_uri"],
            "client_id": private["client_id"],
            "code_verifier": private["code_verifier"],
        },
        private["dpop_jwk"],
        private.get("as_nonce") or None,
    )
    if response.status_code in (400, 401):
        raise AuthError("Bluesky: the code was refused; authorize again")
    tokens = check(response, "Bluesky token")
    if str(tokens.get("sub") or "") != private["did"]:
        raise AuthError("Bluesky: the token is for another account")
    if "atproto" not in str(tokens.get("scope") or "").split():
        raise AuthError("Bluesky: the token lacks the atproto scope")
    session = {
        "did": private["did"],
        "handle": private["handle"],
        "pds": private["pds"],
        "issuer": private["issuer"],
        "token_endpoint": private["token_endpoint"],
        "client_id": private["client_id"],
        "dpop_jwk": private["dpop_jwk"],
        "as_nonce": nonce or "",
        "pds_nonce": "",
        **_token_fields(tokens),
    }
    _write_session(session)
    return session


def _token_fields(tokens: dict[str, Any]) -> dict[str, Any]:
    access = str(tokens.get("access_token") or "")
    refresh = str(tokens.get("refresh_token") or "")
    if not access or not refresh:
        raise AuthError("Bluesky: the answer has no tokens")
    return {
        "access_token": access,
        "refresh_token": refresh,
        "expires_at": time.time() + float(tokens.get("expires_in") or 300),
    }


# --- using the session -------------------------------------------------------------
def _same_account(did: Any) -> Callable[[dict[str, Any]], bool]:
    """Whether a stored session belongs to ``did`` (a reconnect may change it)."""
    return lambda current: current.get("did") == did


async def _refresh(
    client: httpx.AsyncClient, session: dict[str, Any]
) -> dict[str, Any]:
    response, nonce = await _dpop_post(
        client,
        session["token_endpoint"],
        {
            "grant_type": "refresh_token",
            "refresh_token": session["refresh_token"],
            "client_id": session["client_id"],
        },
        session["dpop_jwk"],
        session.get("as_nonce") or None,
    )
    if response.status_code in (400, 401):
        raise AuthError("Bluesky: the session expired; connect Bluesky again")
    renewed = {
        "as_nonce": nonce or "",
        **_token_fields(check(response, "Bluesky refresh")),
    }
    spent = session["refresh_token"]
    # Merged into the stored session only while it is still the one renewed
    # (a reconnect meanwhile wrote a newer one, which stays).
    _merge_session(renewed, when=lambda current: current.get("refresh_token") == spent)
    return {**session, **renewed}


def _usable(session: dict[str, Any], refused: str | None) -> bool:
    """Whether ``session``'s access token can be used as it is.

    ``refused`` is an access token the PDS just refused: renew while the store
    still holds it, but not when another caller already replaced it.
    """
    if refused is not None:
        return session.get("access_token") != refused
    expires = float(session.get("expires_at") or 0)
    return expires - REFRESH_MARGIN_SECONDS > time.time()


async def _current(
    client: httpx.AsyncClient, *, refused: str | None = None
) -> dict[str, Any]:
    session = read_session()
    if not session.get("access_token"):
        raise AuthError("Bluesky is not connected")
    if _usable(session, refused):
        return session
    async with renewal_lock("bluesky"):
        session = read_session()  # another caller may have renewed it
        if not session.get("access_token"):
            raise AuthError("Bluesky is not connected")
        if _usable(session, refused):
            return session
        return await _refresh(client, session)


async def request(
    client: httpx.AsyncClient, method: str, url: str, **kwargs: Any
) -> httpx.Response:
    """A DPoP-bound request to the PDS; renews the token or nonce once if asked."""
    session = await _current(client)
    renewed = False
    nonce = session.get("pds_nonce") or None
    extra_headers = dict(kwargs.pop("headers", {}) or {})
    for _attempt in range(3):
        token = session["access_token"]
        headers = {
            **extra_headers,
            "Authorization": f"DPoP {token}",
            "DPoP": dpop_proof(
                session["dpop_jwk"], method, url, nonce=nonce, access_token=token
            ),
        }
        response = await client.request(method, url, headers=headers, **kwargs)
        fresh_nonce = response.headers.get("DPoP-Nonce")
        if fresh_nonce and fresh_nonce != nonce:
            nonce = fresh_nonce
            session = {**session, "pds_nonce": fresh_nonce}
            # Only the nonce, into the session as stored now (audit v3.0 B1).
            _merge_session(
                {"pds_nonce": fresh_nonce},
                when=_same_account(session.get("did")),
            )
        if _wants_nonce(response):
            continue
        if response.status_code == 401 and not renewed:
            session = await _current(client, refused=token)
            renewed = True
            continue
        return response
    return response
