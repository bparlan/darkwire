"""Connect a platform without pasting a key: start a flow, finish it (M28S1).

A flow's ``start`` says what the operator must do (sign a message or typed data
in a wallet, or open an authorize page); its ``finish`` takes the signature or
code, checks it, and stores the credential. Pending flows live in
``runtime/api_tokens/connect_flows.json`` (0600) so a flow can start in the
dashboard and finish in the CLI, or the other way round.

Methods in this slice: Lens ``wallet``, Farcaster ``wallet``, Mastodon
``oauth``. Every function raises ``ActionError`` on refusal and stores nothing
then: a platform's refusal or a lost connection is mapped onto one too
(audit v3.0 D5), so the dashboard, CLI and MCP never see a bare error.

Every read-change-write of a stored file holds that file's lock
(``token_store.update_private_json``); expired flows, which hold client
secrets and PKCE verifiers, are pruned on every read (audit v3.0 B6).
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from autonomedia.actions.registry import ActionError
from autonomedia.apis.token_store import (
    delete_private_json,
    update_private_json,
)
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
#: Meta's Threads authorize page and token endpoint (M28S2).
THREADS_AUTHORIZE = "https://threads.net/oauth/authorize"
THREADS_GRAPH = "https://graph.threads.net"
#: Post, and read numbers and replies for engagement.
THREADS_SCOPES = (
    "threads_basic,threads_content_publish,threads_manage_insights,threads_read_replies"
)

#: ``.env`` settings a platform's connect flow cannot start without.
FLOW_SETTINGS: dict[str, dict[str, str]] = {
    "threads": {
        "THREADS_APP_ID": "threads_app_id",
        "THREADS_APP_SECRET": "threads_app_secret",
    },
    "farcaster": {"NEYNAR_API_KEY": "neynar_api_key"},
}

METHODS: dict[str, tuple[str, ...]] = {
    "lens": ("wallet",),
    "farcaster": ("wallet",),
    "mastodon": ("oauth",),
    "threads": ("oauth",),
    "nostr": ("bunker", "nostrconnect"),
    "bluesky": ("oauth",),
}

APPROVE_IN_APP = "approve_in_app"
SCAN_QR = "scan_qr"
SIGN_MESSAGE = "sign_message"
SIGN_TYPED_DATA = "sign_typed_data"
OPEN_URL = "open_url"
CHOOSE_ACCOUNT = "choose_account"

#: What ``flow_state`` answers.
FLOW_PENDING = "pending"
FLOW_FINISHED = "finished"
FLOW_EXPIRED = "expired"


# --- stored files ----------------------------------------------------------------
def _token_dir() -> Path:
    return settings.db_path.parent / "api_tokens"


def _flows_path() -> Path:
    return _token_dir() / "connect_flows.json"


def credential_path(platform: str) -> Path:
    """``runtime/api_tokens/<platform>.json``: what the connect flow stored."""
    return _token_dir() / f"{platform}.json"


def store_credential(platform: str, **values: Any) -> None:
    """Merge ``values`` into ``runtime/api_tokens/<platform>.json`` (0600)."""
    update_private_json(
        credential_path(platform), lambda current: {**current, **values}
    )


def _live(flows: dict[str, Any], now: float) -> dict[str, dict[str, Any]]:
    """The flows in ``flows`` that have not expired at ``now``."""
    return {
        flow_id: flow
        for flow_id, flow in flows.items()
        if isinstance(flow, dict) and float(flow.get("expires_at", 0)) > now
    }


def _pending(now: float | None = None) -> dict[str, dict[str, Any]]:
    """The live, unfinished flows; expired ones are removed from the file."""
    flows = _stored_flows(now)
    return {k: v for k, v in flows.items() if "finished" not in v}


def _stored_flows(now: float | None = None) -> dict[str, dict[str, Any]]:
    """Every live entry, with the finished flows' outcomes (no secrets)."""
    current = time.time() if now is None else now

    def prune(flows: dict[str, Any]) -> dict[str, Any] | None:
        live = _live(flows, current)
        return None if len(live) == len(flows) else live

    return _live(update_private_json(_flows_path(), prune), current)


def _new_flow(
    platform: str,
    method: str,
    private: dict[str, Any],
    flow_id: str | None = None,
) -> dict[str, Any]:
    flow_id = flow_id or secrets.token_urlsafe(12)
    now = time.time()
    expires_at = now + FLOW_TTL_SECONDS
    entry = {
        "platform": platform,
        "method": method,
        "expires_at": expires_at,
        **private,
    }
    update_private_json(
        _flows_path(), lambda flows: {**_live(flows, now), flow_id: entry}
    )
    return {
        "flow_id": flow_id,
        "platform": platform,
        "method": method,
        "expires_at": expires_at,
    }


def _take(flow_id: str) -> dict[str, Any]:
    flow = _stored_flows().get(flow_id)
    if flow is not None and "finished" in flow:
        raise ActionError(
            "conflict",
            f"this connect flow already finished: {flow['finished']}",
            "nothing more to do; start again only to connect another account",
        )
    if flow is None:
        raise ActionError(
            "not_found",
            f"no pending connect flow {flow_id}",
            f"flows expire after {FLOW_TTL_SECONDS // 60} minutes; start again",
        )
    return flow


def _done(flow_id: str, detail: str) -> None:
    """Drop the flow's secrets; keep its outcome until it would have expired.

    The dashboard's dialog reads the outcome (``flow_state``) when the flow
    finished elsewhere, as Bluesky's does on its callback page.
    """
    now = time.time()

    def finish_entry(flows: dict[str, Any]) -> dict[str, Any]:
        live = _live(flows, now)
        flow = live.pop(flow_id, None)
        if flow is not None:
            live[flow_id] = {
                "platform": flow["platform"],
                "method": flow["method"],
                "expires_at": flow["expires_at"],
                "finished": detail,
            }
        return live

    update_private_json(_flows_path(), finish_entry)


def _note_error(flow_id: str, message: str) -> None:
    """Remember why the last ``finish`` was refused, for ``flow_state``."""
    now = time.time()

    def note(flows: dict[str, Any]) -> dict[str, Any] | None:
        live = _live(flows, now)
        if flow_id not in live or "finished" in live[flow_id]:
            return None
        live[flow_id] = {**live[flow_id], "error": message}
        return live

    update_private_json(_flows_path(), note)


def flow_state(flow_id: str) -> dict[str, Any]:
    """Where a started flow stands: pending, finished or expired.

    ``detail`` is the outcome of a finished flow, or why the last attempt to
    finish a pending one was refused (empty when nobody tried yet).
    """
    flow = _stored_flows().get(flow_id)
    if flow is None:
        return {"flow_id": flow_id, "state": FLOW_EXPIRED, "detail": ""}
    if "finished" in flow:
        return {
            "flow_id": flow_id,
            "state": FLOW_FINISHED,
            "detail": str(flow["finished"]),
        }
    return {
        "flow_id": flow_id,
        "state": FLOW_PENDING,
        "detail": str(flow.get("error") or ""),
    }


# --- status ----------------------------------------------------------------------
def status(platform: str | None = None) -> list[dict[str, Any]]:
    """Per connectable platform: connected, how, what is missing, which methods.

    ``unset`` names the ``.env`` settings its connect flow still needs. ``api_ready``:
    the official way has what it needs, also while the platform posts through the
    browser.
    """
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
                "api_ready": apis.missing(name) is None,
                "methods": list(METHODS.get(name, ())),
                "unset": [
                    env_name
                    for env_name, attribute in FLOW_SETTINGS.get(name, {}).items()
                    if not getattr(settings, attribute)
                ],
            }
        )
    return rows


def _api_source(platform: str) -> str:
    """``store`` when the credential came from the connect flow, else ``env``."""
    if platform == "lens":
        return "store"
    if platform == "nostr":
        return "env" if settings.nostr_secret_key else "store"
    if platform == "bluesky":
        has_password = settings.bluesky_handle and settings.bluesky_app_password
        return "env" if has_password else "store"
    stored = {
        "mastodon": ("MASTODON_ACCESS_TOKEN", "access_token"),
        "threads": ("THREADS_ACCESS_TOKEN", "access_token"),
        "farcaster": ("NEYNAR_SIGNER_UUID", "signer_uuid"),
    }.get(platform)
    if stored is None:
        return "env"
    import os

    env_name, key = stored
    if os.getenv(env_name, "").strip():
        return "env"
    return "store" if settings.stored_credential(platform, key) else "env"


# --- forget ----------------------------------------------------------------------
def forget(platform: str) -> dict[str, Any]:
    """Delete what the connect flow stored for ``platform`` (audit v3.0 C2).

    Removes ``runtime/api_tokens/<platform>.json`` (a Mastodon or Threads
    token, the Lens session, the Farcaster signer, the Nostr signer's client
    key, the Bluesky session) and the platform's pending flows. ``.env`` is
    never touched: when a credential there still connects the platform, the
    answer says so and names the gap to close.
    """
    if platform not in CONNECTABLE_PLATFORMS:
        raise ActionError("invalid", f"unknown platform {platform}")
    removed = delete_private_json(credential_path(platform))
    now = time.time()

    def drop(flows: dict[str, Any]) -> dict[str, Any]:
        live = _live(flows, now)
        return {k: v for k, v in live.items() if v.get("platform") != platform}

    update_private_json(_flows_path(), drop)
    row = status(platform)[0]
    still = bool(row["connected"]) and row["transport"] == "api"
    return {
        "platform": platform,
        "removed": removed,
        "still_connected": still,
        "detail": (
            f"{row['label']} is still connected through .env; remove its "
            "credentials there to stop posting through the API"
            if still
            else f"{row['label']}: no stored API credentials remain"
        ),
    }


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

    # These need no HTTP: Threads builds a URL, Nostr talks to relays.
    if platform == "threads":
        return _threads_start(params)
    if platform == "nostr":
        return _nostr_start(method, params)
    with platform_errors(platform):
        async with apis.http_client(transport) as client:
            if platform == "lens":
                return await _lens_start(client, params)
            if platform == "farcaster":
                return await _farcaster_start(client, params)
            if platform == "bluesky":
                return await _bluesky_start(client, params)
            return await _mastodon_start(client, params)


async def finish(
    flow_id: str,
    params: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Complete a started flow with its signature or code; store the credential."""
    flow = _take(flow_id)
    try:
        result = await _finish(flow_id, flow, params, transport)
    except ActionError as exc:
        _note_error(flow_id, exc.message)
        raise
    _done(flow_id, str(result.get("detail") or "connected"))
    return result


async def _finish(
    flow_id: str,
    flow: dict[str, Any],
    params: dict[str, Any],
    transport: httpx.AsyncBaseTransport | None,
) -> dict[str, Any]:
    from autonomedia import apis

    if flow["platform"] == "nostr":  # relays only, no HTTP
        return await _nostr_finish(flow)
    with platform_errors(flow["platform"]):
        async with apis.http_client(transport) as client:
            if flow["platform"] == "lens":
                result = await _lens_finish(client, flow, params)
                return await _with_posting_check(result, transport)
            if flow["platform"] == "farcaster":
                return await _farcaster_finish(client, flow, params)
            if flow["platform"] == "threads":
                return await _threads_finish(client, flow_id, flow, params)
            if flow["platform"] == "bluesky":
                return await _bluesky_finish(client, flow_id, flow, params)
            return await _mastodon_finish(client, flow, params)


@contextmanager
def platform_errors(platform: str) -> Iterator[None]:
    """Turn a platform's refusal or a lost connection into an ``ActionError``.

    A refusal keeps its message (the client wrote it, without secrets). A
    transport error names only its type: its text can carry a request URL,
    and with it a token sent as a query parameter (audit v3.0 D5).
    """
    from autonomedia.apis import ApiError, AuthError

    label = PLATFORM_META[platform].label if platform in PLATFORM_META else platform
    try:
        yield
    except ActionError:
        raise
    except AuthError as exc:
        raise ActionError(
            "invalid", str(exc), "check the account and try again"
        ) from None
    except ApiError as exc:
        raise ActionError("conflict", str(exc), "try again in a moment") from None
    except httpx.HTTPError as exc:
        raise ActionError(
            "conflict",
            f"{label} could not be reached ({type(exc).__name__})",
            "check the connection and try again",
        ) from None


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
    if not found:
        raise ActionError(
            "not_found",
            "this wallet owns or manages no Lens account",
            "add it as an account manager in your Lens app, or check the address",
        )
    wanted = str(params.get("account") or "").strip().lower().lstrip("@")
    if wanted:
        handles = ", ".join(a["handle"] or a["address"] for a in found)
        found = [
            a
            for a in found
            if wanted in (a["address"].lower(), a["handle"].lower().lstrip("@"))
        ]
        if not found:
            raise ActionError(
                "not_found",
                f"this wallet has no Lens account {params['account']}",
                f"it has {handles}",
            )
    if len(found) > 1:
        # Nothing is pending yet: the next start names the account.
        return {
            "platform": "lens",
            "method": "wallet",
            "step": CHOOSE_ACCOUNT,
            "address": address,
            "accounts": [
                {
                    "address": a["address"],
                    "handle": a["handle"],
                    "owned": bool(a["owned"]),
                }
                for a in found
            ],
            "note": (
                "This wallet has several Lens accounts. Start again with "
                "account=@name to pick the one ownwire posts to."
            ),
        }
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


async def _with_posting_check(
    result: dict[str, Any], transport: httpx.AsyncBaseTransport | None
) -> dict[str, Any]:
    """Add whether the new sign-in can post: Lens accepts one that cannot.

    ``can_post`` is ``None`` when the check gave no clear answer.
    """
    from autonomedia import apis

    checked = await apis.probe(result["platform"], transport_override=transport)
    result["can_post"] = checked["live"]
    if checked["live"] is False:
        result["detail"] += f", but it cannot post: {checked['reason']}"
    return result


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
def mastodon_server(raw: str) -> str:
    """The server named by a handle, a profile address or a bare host.

    Takes ``@you@mastodon.social``, ``you@mastodon.social``,
    ``https://mastodon.social/@you`` and ``mastodon.social``.
    """
    from autonomedia.core.netutil import public_hostname

    hint = "for example @you@mastodon.social, or just mastodon.social"
    value = raw.strip()
    bare = re.sub(r"^https?://", "", value, flags=re.IGNORECASE)
    host = re.split(r"[/?#]", bare, maxsplit=1)[0]
    if bare == value:  # a handle; an address with a user in it stays refused
        host = host.rsplit("@", 1)[-1]
    if "." not in host:
        raise ActionError("invalid", f"{raw}: which Mastodon server is that on?", hint)
    try:
        return public_hostname(host)
    except ValueError as exc:
        raise ActionError("invalid", str(exc), hint) from None


async def _mastodon_start(
    client: httpx.AsyncClient, params: dict[str, Any]
) -> dict[str, Any]:
    from autonomedia.apis import check

    instance = mastodon_server(
        _need(
            params,
            "instance",
            "your handle or server, for example @you@mastodon.social",
        )
    )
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
        "note": f"Open the page, authorize ownwire on {instance}, paste the code.",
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


# --- Threads (M28S2) -------------------------------------------------------------
def _threads_start(params: dict[str, Any]) -> dict[str, Any]:
    if not settings.threads_app_id or not settings.threads_app_secret:
        raise ActionError(
            "invalid",
            "THREADS_APP_ID and THREADS_APP_SECRET are not both set",
            "add them to .env from your Meta app (Use cases > Threads > Settings), "
            "then restart ownwire",
        )
    redirect = str(params.get("redirect_uri") or settings.threads_redirect_uri).strip()
    if not redirect.startswith("https://"):
        raise ActionError(
            "invalid",
            "this step needs redirect_uri: the https address registered in the app",
            "set THREADS_REDIRECT_URI in .env, or pass redirect_uri",
        )
    flow = _new_flow("threads", "oauth", {"redirect_uri": redirect})
    url = f"{THREADS_AUTHORIZE}?" + urlencode(
        {
            "client_id": settings.threads_app_id,
            "redirect_uri": redirect,
            "scope": THREADS_SCOPES,
            "response_type": "code",
            "state": flow["flow_id"],
        }
    )
    return {
        **flow,
        "step": OPEN_URL,
        "url": url,
        "note": (
            "Open the page and allow ownwire. Meta then opens your redirect "
            "address with ?code=... : paste that code, or the whole address."
        ),
    }


def _threads_answer(raw: str) -> dict[str, str]:
    """The query of a pasted redirected address; ``{"code": raw}`` for a bare code."""
    from urllib.parse import parse_qs, urlparse

    value = raw.strip()
    if "code=" not in value:
        return {"code": value}
    query = urlparse(value).query or value.split("?", 1)[-1]
    return {key: values[0] for key, values in parse_qs(query).items() if values}


def threads_code(raw: str) -> str:
    """The code from a pasted value: the code itself, or the redirected URL."""
    return _threads_answer(raw).get("code", "").removesuffix("#_").strip()


def threads_state(raw: str) -> str:
    """The ``state`` of a pasted redirected address; empty for a bare code."""
    return _threads_answer(raw).get("state", "").removesuffix("#_").strip()


async def _threads_finish(
    client: httpx.AsyncClient,
    flow_id: str,
    flow: dict[str, Any],
    params: dict[str, Any],
) -> dict[str, Any]:
    from autonomedia.apis import check, threads
    from autonomedia.apis._http import bearer

    pasted = _need(params, "code", "the code from the redirected address")
    state = threads_state(pasted)
    # The state is the flow id (as Bluesky's): an address from another flow,
    # or one planted by someone else, is refused (audit v3.0 C8).
    if state and state != flow_id:
        raise ActionError("invalid", "that answer belongs to another connect flow")
    code = threads_code(pasted)
    if not code:
        raise ActionError("invalid", "no code found in what was pasted")
    response = await client.post(
        f"{THREADS_GRAPH}/oauth/access_token",
        data={
            "client_id": settings.threads_app_id,
            "client_secret": settings.threads_app_secret,
            "grant_type": "authorization_code",
            "redirect_uri": flow["redirect_uri"],
            "code": code,
        },
    )
    if response.status_code in (400, 401):
        raise ActionError(
            "invalid", "the code was refused", "authorize again for a new code"
        )
    short = str(check(response, "Threads token").get("access_token") or "")
    if not short:
        raise ActionError("conflict", "Threads returned no access token")
    exchanged = await client.get(
        f"{THREADS_GRAPH}/access_token",
        params={
            "grant_type": "th_exchange_token",
            "client_secret": settings.threads_app_secret,
            "access_token": short,
        },
    )
    long_lived = str(
        check(exchanged, "Threads long-lived token").get("access_token") or ""
    )
    if not long_lived:
        raise ActionError("conflict", "Threads returned no long-lived token")
    me = check(
        await client.get(
            f"{THREADS_GRAPH}/v1.0/me",
            params={"fields": "username"},
            headers=bearer(long_lived),
        ),
        "Threads account",
    )
    threads.save_connected_token(long_lived)
    return {
        "platform": "threads",
        "connected": True,
        "detail": f"connected as @{me.get('username')}",
    }


# --- Nostr remote signer (NIP-46, M28S2) -------------------------------------------
def _nostr_start(method: str, params: dict[str, Any]) -> dict[str, Any]:
    import segno

    from autonomedia.apis import nip46, nostr

    client_secret = nip46.new_client_secret()
    if method == "bunker":
        raw = _need(params, "bunker", "the bunker:// address your signer app shows")
        try:
            remote, relays, secret = nip46.parse_bunker(raw)
        except ValueError as exc:
            raise ActionError("invalid", str(exc)) from None
        flow = _new_flow(
            "nostr",
            "bunker",
            {
                "client_secret": client_secret.hex(),
                "remote_pubkey": remote,
                "relays": relays,
                "secret": secret,
            },
        )
        return {
            **flow,
            "step": APPROVE_IN_APP,
            "note": (
                "Press Finish, then approve ownwire in your signer app when it "
                f"asks (ownwire waits {nip46.APPROVAL_WAIT_SECONDS} s)."
            ),
        }
    secret = secrets.token_hex(8)
    relays = nostr.relays()
    uri = nip46.nostrconnect_uri(nostr.public_key(client_secret), relays, secret)
    flow = _new_flow(
        "nostr",
        "nostrconnect",
        {
            "client_secret": client_secret.hex(),
            "remote_pubkey": "",
            "relays": relays,
            "secret": secret,
        },
    )
    return {
        **flow,
        "step": SCAN_QR,
        "uri": uri,
        "qr_svg": segno.make(uri).svg_inline(scale=QR_SCALE),
        "note": (
            "Scan the code with your signer app (or paste the address into it); "
            f"ownwire waits {nip46.APPROVAL_WAIT_SECONDS} s."
        ),
    }


async def _nostr_finish(flow: dict[str, Any]) -> dict[str, Any]:
    from autonomedia.apis import nip46, nostr

    signer = nip46.RemoteSigner(
        client_secret=bytes.fromhex(flow["client_secret"]),
        remote_pubkey=str(flow["remote_pubkey"]),
        relays=list(flow["relays"]),
        secret=str(flow["secret"]),
    )
    try:
        if flow["method"] == "bunker":
            pubkey = await nip46.connect_bunker(signer)
        else:
            pubkey = await nip46.await_nostrconnect(signer)
    except nip46.AuthChallenge as exc:
        raise ActionError(
            "conflict", "the signer asks you to approve first", exc.url
        ) from None
    except nip46.Nip46Error as exc:
        raise ActionError(
            "conflict", str(exc), "try again; keep the signer app open"
        ) from None
    nostr.save_remote_signer(signer)
    return {
        "platform": "nostr",
        "connected": True,
        "detail": f"signing through your signer app as {nostr.short_npub(pubkey)}",
    }


# --- Bluesky OAuth (M28S2) ---------------------------------------------------------
async def _bluesky_start(
    client: httpx.AsyncClient, params: dict[str, Any]
) -> dict[str, Any]:
    from autonomedia.apis import ApiError, AuthError, atproto_oauth

    handle = _need(params, "handle", "your Bluesky handle, for example you.bsky.social")
    flow_id = secrets.token_urlsafe(12)  # also the OAuth state
    try:
        url, private = await atproto_oauth.begin(client, handle, flow_id)
    except (ApiError, AuthError) as exc:
        raise ActionError("invalid", str(exc)) from None
    flow = _new_flow("bluesky", "oauth", {"private": private}, flow_id=flow_id)
    return {
        **flow,
        "step": OPEN_URL,
        "url": url,
        "redirects": True,
        "note": (
            "Open the page and approve ownwire. Bluesky then sends you back to "
            "your ownwire app, which finishes by itself: there is no code to copy."
        ),
    }


def bluesky_callback(raw: str) -> dict[str, str]:
    """``code``, ``state`` and ``iss`` from the redirected address (or a code)."""
    from urllib.parse import parse_qs, urlparse

    value = raw.strip()
    if "code=" not in value:
        return {"code": value}
    query = urlparse(value).query or value.split("?", 1)[-1]
    found = parse_qs(query)
    return {key: values[0] for key, values in found.items() if values}


async def _bluesky_finish(
    client: httpx.AsyncClient,
    flow_id: str,
    flow: dict[str, Any],
    params: dict[str, Any],
) -> dict[str, Any]:
    from autonomedia.apis import ApiError, AuthError, atproto_oauth

    answer = bluesky_callback(_need(params, "code", "the redirected address or code"))
    if answer.get("error"):
        raise ActionError("conflict", f"Bluesky refused: {answer['error']}")
    if answer.get("state") and answer["state"] != flow_id:
        raise ActionError("invalid", "that answer belongs to another connect flow")
    if not answer.get("code"):
        raise ActionError("invalid", "no code found in what was pasted")
    try:
        session = await atproto_oauth.complete(
            client, flow["private"], answer["code"], answer.get("iss")
        )
    except (ApiError, AuthError) as exc:
        raise ActionError("invalid", str(exc)) from None
    return {
        "platform": "bluesky",
        "connected": True,
        "detail": f"connected as @{session['handle']} (OAuth)",
    }
