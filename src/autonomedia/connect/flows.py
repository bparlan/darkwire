"""Connect a platform without pasting a key: start a flow, finish it (M28S1).

A flow's ``start`` says what the operator must do (sign a message or typed data
in a wallet, or open an authorize page); its ``finish`` takes the signature or
code, checks it, and stores the credential. Pending flows live in
``runtime/api_tokens/connect_flows.json`` (0600) so a flow can start in the
dashboard and finish in the CLI, or the other way round.

Methods in this slice: Lens ``wallet``, Farcaster ``wallet``, Mastodon
``oauth``. Every function raises ``ActionError`` on refusal and stores nothing
then.
"""

from __future__ import annotations

import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from autonomedia.actions.registry import ActionError
from autonomedia.apis.token_store import read_private_json, write_private_json
from autonomedia.core.config import CONNECTABLE_PLATFORMS, settings
from autonomedia.core.config.platforms import PLATFORM_META

#: How long a started flow can be finished (a wallet popup, an authorize page).
FLOW_TTL_SECONDS = 600
#: Farcaster's signed key request stays valid for a day (Neynar's guidance).
FARCASTER_DEADLINE_SECONDS = 86_400
#: Mastodon's out-of-band redirect: the instance shows the code to paste.
MASTODON_OOB = "urn:ietf:wg:oauth:2.0:oob"
#: Read for engagement and the inbox; write statuses to post.
MASTODON_SCOPES = "read write:statuses"
#: Pixels per QR module in the SVG the dashboard shows.
QR_SCALE = 5

METHODS: dict[str, tuple[str, ...]] = {
    "lens": ("wallet",),
    "farcaster": ("wallet",),
    "mastodon": ("oauth",),
}

SIGN_MESSAGE = "sign_message"
SIGN_TYPED_DATA = "sign_typed_data"
OPEN_URL = "open_url"


# --- stored files ----------------------------------------------------------------
def _token_dir() -> Path:
    return settings.db_path.parent / "api_tokens"


def _flows_path() -> Path:
    return _token_dir() / "connect_flows.json"


def store_credential(platform: str, **values: Any) -> None:
    """Merge ``values`` into ``runtime/api_tokens/<platform>.json`` (0600)."""
    path = _token_dir() / f"{platform}.json"
    write_private_json(path, {**read_private_json(path), **values})


def _pending(now: float | None = None) -> dict[str, dict[str, Any]]:
    current = time.time() if now is None else now
    flows = read_private_json(_flows_path())
    return {
        flow_id: flow
        for flow_id, flow in flows.items()
        if isinstance(flow, dict) and float(flow.get("expires_at", 0)) > current
    }


def _save_pending(flows: dict[str, dict[str, Any]]) -> None:
    write_private_json(_flows_path(), flows)


def _new_flow(platform: str, method: str, private: dict[str, Any]) -> dict[str, Any]:
    flow_id = secrets.token_urlsafe(12)
    expires_at = time.time() + FLOW_TTL_SECONDS
    flows = _pending()
    flows[flow_id] = {
        "platform": platform,
        "method": method,
        "expires_at": expires_at,
        **private,
    }
    _save_pending(flows)
    return {
        "flow_id": flow_id,
        "platform": platform,
        "method": method,
        "expires_at": expires_at,
    }


def _take(flow_id: str) -> dict[str, Any]:
    flow = _pending().get(flow_id)
    if flow is None:
        raise ActionError(
            "not_found",
            f"no pending connect flow {flow_id}",
            f"flows expire after {FLOW_TTL_SECONDS // 60} minutes; start again",
        )
    return flow


def _done(flow_id: str) -> None:
    flows = _pending()
    flows.pop(flow_id, None)
    _save_pending(flows)


# --- status ----------------------------------------------------------------------
def status(platform: str | None = None) -> list[dict[str, Any]]:
    """Per connectable platform: connected, how, what is missing, which methods."""
    from autonomedia import apis
    from autonomedia.core import sessions

    names = [platform] if platform else list(CONNECTABLE_PLATFORMS)
    unknown = [name for name in names if name not in CONNECTABLE_PLATFORMS]
    if unknown:
        raise ActionError("invalid", f"unknown platform {', '.join(unknown)}")
    rows = []
    for name in names:
        transport = apis.transport(name)
        if transport == apis.API:
            gap = apis.missing(name)
            source = _api_source(name) if gap is None else None
            connected = gap is None
        else:
            state = sessions.session_state(name)
            connected = sessions.usable(state)
            gap = None if connected else str(state.get("reason") or "not connected")
            source = "session" if connected else None
        rows.append(
            {
                "platform": name,
                "label": PLATFORM_META[name].label,
                "transport": transport,
                "connected": connected,
                "source": source,
                "missing": gap,
                "methods": list(METHODS.get(name, ())),
            }
        )
    return rows


def _api_source(platform: str) -> str:
    """``store`` when the credential came from the connect flow, else ``env``."""
    if platform == "lens":
        return "store"
    stored = {
        "mastodon": ("MASTODON_ACCESS_TOKEN", "access_token"),
        "farcaster": ("NEYNAR_SIGNER_UUID", "signer_uuid"),
    }.get(platform)
    if stored is None:
        return "env"
    import os

    env_name, key = stored
    if os.getenv(env_name, "").strip():
        return "env"
    return "store" if settings.stored_credential(platform, key) else "env"


# --- start / finish --------------------------------------------------------------
async def start(
    platform: str,
    method: str,
    params: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Begin connecting ``platform`` with ``method``; return the next step."""
    if method not in METHODS.get(platform, ()):
        offered = ", ".join(METHODS.get(platform, ())) or "none yet"
        raise ActionError(
            "invalid",
            f"{platform} has no connect method {method!r}",
            f"methods for {platform}: {offered}",
        )
    from autonomedia import apis

    async with apis.http_client(transport) as client:
        if platform == "lens":
            return await _lens_start(client, params)
        if platform == "farcaster":
            return await _farcaster_start(client, params)
        return await _mastodon_start(client, params)


async def finish(
    flow_id: str,
    params: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Complete a started flow with its signature or code; store the credential."""
    from autonomedia import apis

    flow = _take(flow_id)
    async with apis.http_client(transport) as client:
        if flow["platform"] == "lens":
            result = await _lens_finish(client, flow, params)
        elif flow["platform"] == "farcaster":
            result = await _farcaster_finish(client, flow, params)
        else:
            result = await _mastodon_finish(client, flow, params)
    _done(flow_id)
    return result


def _need(params: dict[str, Any], name: str, hint: str) -> str:
    value = str(params.get(name) or "").strip()
    if not value:
        raise ActionError("invalid", f"this step needs {name}", hint)
    return value


def _address(params: dict[str, Any]) -> str:
    address = _need(params, "address", "the wallet address, 0x and 40 hex characters")
    if not (address.startswith("0x") and len(address) == 42):
        raise ActionError("invalid", "that is not a wallet address")
    return address


# --- Lens ------------------------------------------------------------------------
async def _lens_start(
    client: httpx.AsyncClient, params: dict[str, Any]
) -> dict[str, Any]:
    from autonomedia.apis import lens

    address = _address(params)
    found = await lens.accounts(client, address)
    wanted = str(params.get("account") or "").lower().lstrip("@")
    if wanted:
        found = [
            a
            for a in found
            if wanted in (a["address"].lower(), a["handle"].lower().lstrip("@"))
        ]
    if not found:
        raise ActionError(
            "not_found",
            "this wallet owns or manages no Lens account",
            "add it as an account manager in your Lens app, or check the address",
        )
    if len(found) > 1:
        handles = ", ".join(a["handle"] or a["address"] for a in found)
        raise ActionError(
            "invalid",
            f"this wallet has several Lens accounts: {handles}",
            "pass account=@name to pick one",
        )
    account = found[0]
    challenge = await lens.challenge(client, address, account)
    flow = _new_flow(
        "lens",
        "wallet",
        {
            "address": address,
            "account": account,
            "challenge_id": challenge["id"],
            "message": challenge["text"],
        },
    )
    return {
        **flow,
        "step": SIGN_MESSAGE,
        "address": address,
        "message": challenge["text"],
        "account": account["handle"] or account["address"],
        "note": "Signing proves the address; it cannot move funds or approve anything.",
    }


async def _lens_finish(
    client: httpx.AsyncClient, flow: dict[str, Any], params: dict[str, Any]
) -> dict[str, Any]:
    from autonomedia.apis import lens

    signature = _need(params, "signature", "the signature your wallet produced")
    try:
        signer = lens.signer_of(flow["message"], signature)
    except ValueError as exc:
        raise ActionError("invalid", str(exc)) from None
    if signer.lower() != flow["address"].lower():
        raise ActionError(
            "invalid",
            f"that signature is from {signer}, not {flow['address']}",
            "sign with the same wallet, and the message exactly as shown",
        )
    await lens.authenticate(client, flow["challenge_id"], signature, flow["account"])
    handle = flow["account"]["handle"] or flow["account"]["address"]
    return {"platform": "lens", "connected": True, "detail": f"signed in to {handle}"}


# --- Farcaster -------------------------------------------------------------------
def farcaster_typed_data(fid: int, public_key: str, deadline: int) -> dict[str, Any]:
    """The SignedKeyRequest as ``eth_signTypedData_v4`` takes it."""
    from autonomedia.apis import farcaster

    return {
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            **farcaster.EIP712_TYPES,
        },
        "primaryType": "SignedKeyRequest",
        "domain": dict(farcaster.EIP712_DOMAIN),
        "message": {
            "requestFid": fid,
            "key": "0x" + public_key.removeprefix("0x"),
            "deadline": deadline,
        },
    }


def typed_data_signer(typed_data: dict[str, Any], signature: str) -> str:
    """The address that signed ``typed_data``; ``ActionError`` if malformed."""
    from eth_account import Account
    from eth_account.messages import encode_typed_data

    value = signature.strip()
    if not value.startswith("0x"):
        value = "0x" + value
    try:
        return str(
            Account.recover_message(
                encode_typed_data(full_message=typed_data), signature=value
            )
        )
    except Exception:  # noqa: BLE001 - eth-account raises several kinds
        raise ActionError(
            "invalid", "that is not a valid typed-data signature"
        ) from None


async def _farcaster_start(
    client: httpx.AsyncClient, params: dict[str, Any]
) -> dict[str, Any]:
    from autonomedia.apis import farcaster

    if not settings.neynar_api_key:
        raise ActionError(
            "invalid",
            "NEYNAR_API_KEY is not set",
            "get a free key at dev.neynar.com and add it to .env first",
        )
    try:
        fid = int(_need(params, "fid", "the fid of the account that signs"))
    except ValueError:
        raise ActionError("invalid", "fid must be a number") from None
    owner = await farcaster.user(client, fid)
    custody = str(owner.get("custody_address") or "")
    if not custody:
        raise ActionError("not_found", f"fid {fid} has no custody address")
    made = await farcaster.create_signer(client)
    deadline = int(time.time()) + FARCASTER_DEADLINE_SECONDS
    typed = farcaster_typed_data(fid, str(made["public_key"]), deadline)
    flow = _new_flow(
        "farcaster",
        "wallet",
        {
            "fid": fid,
            "custody": custody,
            "signer_uuid": str(made["signer_uuid"]),
            "deadline": deadline,
            "typed_data": typed,
        },
    )
    return {
        **flow,
        "step": SIGN_TYPED_DATA,
        "address": custody,
        "typed_data": typed,
        "account": f"@{owner.get('username')} (fid {fid})",
        "note": "Sign with the wallet that holds this account's custody address.",
    }


async def _farcaster_finish(
    client: httpx.AsyncClient, flow: dict[str, Any], params: dict[str, Any]
) -> dict[str, Any]:
    import segno

    from autonomedia.apis import farcaster

    signature = _need(
        params, "signature", "the typed-data signature your wallet produced"
    )
    signer = typed_data_signer(flow["typed_data"], signature)
    if signer.lower() != flow["custody"].lower():
        raise ActionError(
            "invalid",
            f"that signature is from {signer}, not the custody address "
            f"{flow['custody']}",
            "sign with the wallet that holds the account's custody address",
        )
    if not signature.startswith("0x"):
        signature = "0x" + signature
    registered = await farcaster.register_signer(
        client, flow["signer_uuid"], int(flow["fid"]), int(flow["deadline"]), signature
    )
    store_credential("farcaster", signer_uuid=flow["signer_uuid"], fid=flow["fid"])
    url = str(registered.get("signer_approval_url") or "")
    return {
        "platform": "farcaster",
        "connected": False,
        "detail": "approve the signer in the Farcaster app to finish",
        "approval_url": url,
        "qr_svg": segno.make(url).svg_inline(scale=QR_SCALE) if url else "",
    }


# --- Mastodon --------------------------------------------------------------------
async def _mastodon_start(
    client: httpx.AsyncClient, params: dict[str, Any]
) -> dict[str, Any]:
    from autonomedia.apis import check
    from autonomedia.core.netutil import public_hostname

    raw = _need(params, "instance", "your server, for example mastodon.social")
    try:
        instance = public_hostname(raw)
    except ValueError as exc:
        raise ActionError("invalid", f"{raw}: {exc}") from None
    response = await client.post(
        f"https://{instance}/api/v1/apps",
        data={
            "client_name": "Darkwire",
            "redirect_uris": MASTODON_OOB,
            "scopes": MASTODON_SCOPES,
        },
    )
    app = check(response, "Mastodon app registration")
    client_id = str(app.get("client_id") or "")
    client_secret = str(app.get("client_secret") or "")
    if not client_id or not client_secret:
        raise ActionError("conflict", f"{instance} did not register the app")
    url = f"https://{instance}/oauth/authorize?" + urlencode(
        {
            "client_id": client_id,
            "scope": MASTODON_SCOPES,
            "redirect_uri": MASTODON_OOB,
            "response_type": "code",
        }
    )
    flow = _new_flow(
        "mastodon",
        "oauth",
        {"instance": instance, "client_id": client_id, "client_secret": client_secret},
    )
    return {
        **flow,
        "step": OPEN_URL,
        "url": url,
        "note": f"Open the page, authorize Darkwire on {instance}, paste the code.",
    }


async def _mastodon_finish(
    client: httpx.AsyncClient, flow: dict[str, Any], params: dict[str, Any]
) -> dict[str, Any]:
    from autonomedia.apis import check
    from autonomedia.apis._http import bearer

    code = _need(params, "code", "the code the authorize page showed")
    instance = flow["instance"]
    response = await client.post(
        f"https://{instance}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": flow["client_id"],
            "client_secret": flow["client_secret"],
            "redirect_uri": MASTODON_OOB,
            "scope": MASTODON_SCOPES,
        },
    )
    if response.status_code in (400, 401):
        raise ActionError(
            "invalid", "the code was refused", "authorize again for a new code"
        )
    token = str(check(response, "Mastodon token").get("access_token") or "")
    if not token:
        raise ActionError("conflict", f"{instance} returned no access token")
    me = check(
        await client.get(
            f"https://{instance}/api/v1/accounts/verify_credentials",
            headers=bearer(token),
        ),
        "Mastodon account",
    )
    store_credential("mastodon", instance=instance, access_token=token)
    return {
        "platform": "mastodon",
        "connected": True,
        "detail": f"connected as @{me.get('acct')} on {instance}",
    }
