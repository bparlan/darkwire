"""Lens through its GraphQL API: session, post, read-back, numbers, inbox, login.

Every request goes to an ``httpx.MockTransport``: nothing reaches Lens or Grove.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from typing import Any

import httpx
import pytest

from autonomedia import apis
from autonomedia.apis import lens
from autonomedia.core.database import init_db
from autonomedia.core.status import FAILED, NEEDS_AUTH, NEEDS_REVIEW, PUBLISHED
from autonomedia.platforms.lens.task_handler import LensHandler

# Hardhat's public test phrase and its first key: well-known throwaways.
TEST_PHRASE = "test test test test test test test test test test test junk"
TEST_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
TEST_ADDRESS = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
ACCOUNT = "0x1111111111111111111111111111111111111111"
TX = "0x" + "ab" * 32
POST_ID = "1234567890"


def jwt(exp: float) -> str:
    def part(data: dict[str, Any]) -> str:
        raw = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
        return raw.rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'exp': int(exp)})}.sig"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    init_db()
    monkeypatch.setattr(apis, "EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setattr(lens, "WAIT_INTERVAL", 0)


def signed_in(access_exp: float | None = None) -> None:
    lens.save_tokens(
        {
            "accessToken": jwt(access_exp or time.time() + 600),
            "refreshToken": "refresh-1",
            "idToken": "id-1",
        },
        account=ACCOUNT,
        username="@me",
        app=lens.PUBLIC_APP,
    )


def operation(request: httpx.Request) -> str:
    if request.url.host == "api.grove.storage":
        return "grove"
    query = json.loads(request.content)["query"]
    return query.split("(")[0].split("{")[0].split()[-1]


def post_node(**extra: Any) -> dict[str, Any]:
    return {
        "__typename": "Post",
        "id": POST_ID,
        "slug": "slug1",
        "timestamp": "2026-12-18T10:00:00+00:00",
        "author": {"address": ACCOUNT, "username": {"localName": "me"}},
        "commentOn": None,
        "quoteOf": None,
        "metadata": {"__typename": "TextOnlyMetadata", "content": "hello lens"},
        **extra,
    }


def fake(answers: dict[str, Any]):
    """Route GraphQL by operation name, Grove by host; record every request."""
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "api.grove.storage":
            answer = answers.get("grove", {"uri": "lens://abc", "storage_key": "abc"})
            return httpx.Response(201, json=answer)
        name = operation(request)
        answer = answers.get(name)
        if answer is None:
            return httpx.Response(200, json={"errors": [{"message": f"no {name}"}]})
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json={"data": answer})

    return httpx.MockTransport(route), seen


HAPPY = {
    "Post": {"post": {"__typename": "PostResponse", "hash": TX}},
    "Status": {"transactionStatus": {"__typename": "FinishedTransactionStatus"}},
    "Read": {"post": post_node()},
}


def publish(transport, text="hello lens #Darkwire"):
    return asyncio.run(apis.publish("lens", text, "k-1", transport_override=transport))


# --- rendering and routing -------------------------------------------------------
def test_lens_is_always_on_the_api_and_has_no_composer():
    assert apis.uses_api("lens")
    handler = LensHandler("/tmp/unused")
    with pytest.raises(ValueError, match="no browser composer"):
        asyncio.run(handler.compose("x"))
    long = handler.format_post("word " * 400, ["#tag"], "https://ex.com")
    assert len(long) <= 1000 and long.endswith("... #tag https://ex.com")


def test_metadata_is_text_only_with_a_stable_id_and_tags():
    one = lens.metadata("Ship it #Darkwire #darkwire #oss.", "k-1")
    assert one["$schema"] == lens.METADATA_SCHEMA
    assert one["lens"]["mainContentFocus"] == "TEXT_ONLY"
    assert one["lens"]["content"] == "Ship it #Darkwire #darkwire #oss."
    assert one["lens"]["tags"] == ["darkwire", "oss"]
    assert one["lens"]["id"] == lens.metadata("other", "k-1")["lens"]["id"]
    assert one["lens"]["id"] != lens.metadata("other", "k-2")["lens"]["id"]
    assert "tags" not in lens.metadata("no tags here", "k")["lens"]


def test_token_expiry_reads_the_jwt():
    exp = time.time() + 600
    assert abs(lens.token_expiry(jwt(exp)).timestamp() - int(exp)) < 1
    assert lens.token_expiry("garbage").timestamp() <= time.time() + 1


# --- session -------------------------------------------------------------------------
def test_missing_until_signed_in_and_the_store_is_private():
    assert "lens-login" in (apis.missing("lens") or "")
    signed_in()
    assert apis.missing("lens") is None
    assert oct(os.stat(lens.store_path()).st_mode & 0o777) == "0o600"


def test_not_signed_in_is_needs_auth_and_sends_nothing():
    transport, seen = fake(HAPPY)
    result = publish(transport)
    assert result["status"] == NEEDS_AUTH
    assert seen == []


def test_an_expired_access_token_is_renewed_and_stored():
    signed_in(access_exp=time.time() - 10)
    fresh = jwt(time.time() + 600)
    transport, seen = fake(
        {
            **HAPPY,
            "Refresh": {
                "refresh": {
                    "__typename": "AuthenticationTokens",
                    "accessToken": fresh,
                    "refreshToken": "refresh-2",
                    "idToken": "id-2",
                }
            },
        }
    )
    assert publish(transport)["status"] == PUBLISHED
    assert operation(seen[0]) == "Refresh"
    assert json.loads(seen[0].content)["variables"]["request"] == {
        "refreshToken": "refresh-1"
    }
    store = lens.read_store()
    assert store["refresh_token"] == "refresh-2"
    assert store["access_token"] == fresh
    assert store["account"] == ACCOUNT  # the identity survives a renewal
    post = next(r for r in seen if operation(r) == "Post")
    assert post.headers["Authorization"] == f"Bearer {fresh}"


def test_a_refused_renewal_is_needs_auth():
    signed_in(access_exp=time.time() - 10)
    transport, seen = fake(
        {"Refresh": {"refresh": {"__typename": "ForbiddenError", "reason": "revoked"}}}
    )
    result = publish(transport)
    assert result["status"] == NEEDS_AUTH
    assert "lens-login" in result["error"]
    assert [operation(r) for r in seen] == ["Refresh"]


def test_unauthenticated_graphql_error_is_needs_auth():
    signed_in()
    transport, _ = fake(
        {
            "Post": httpx.Response(
                200,
                json={
                    "errors": [
                        {
                            "message": "Unauthenticated",
                            "extensions": {"code": "UNAUTHENTICATED"},
                        }
                    ]
                },
            )
        }
    )
    assert publish(transport)["status"] == NEEDS_AUTH


# --- posting ---------------------------------------------------------------------
def test_publish_uploads_metadata_posts_waits_and_reads_back():
    signed_in()
    transport, seen = fake(HAPPY)
    result = publish(transport)
    assert result["status"] == PUBLISHED
    assert result["url"] == "https://hey.xyz/posts/slug1"
    assert result["external_id"] == POST_ID
    assert result["observed_text"] == "hello lens"
    grove = seen[0]
    assert grove.url.host == "api.grove.storage"
    assert grove.url.params["chain_id"] == "232"
    assert json.loads(grove.content)["lens"]["content"] == "hello lens #Darkwire"
    post = seen[1]
    assert json.loads(post.content)["variables"]["request"] == {
        "contentUri": "lens://abc"
    }
    assert post.headers["Origin"] == lens.ORIGIN
    reads = [json.loads(r.content)["variables"] for r in seen if operation(r) == "Read"]
    assert reads[0] == {"request": {"txHash": TX}}
    assert reads[-1] == {"request": {"post": POST_ID}}  # the read-back


def test_a_post_that_needs_a_wallet_signature_sends_nothing():
    signed_in()
    transport, seen = fake(
        {
            "Post": {
                "post": {
                    "__typename": "SponsoredTransactionRequest",
                    "reason": "Signless is disabled",
                    "sponsoredReason": "SIGNLESS_DISABLED",
                }
            }
        }
    )
    result = publish(transport)
    assert result["status"] == NEEDS_AUTH
    assert "signless" in result["error"] and "Nothing was sent" in result["error"]
    assert "Status" not in [operation(r) for r in seen]


def test_a_refused_post_or_failed_transaction_is_failed():
    signed_in()
    refused, _ = fake(
        {"Post": {"post": {"__typename": "TransactionWillFail", "reason": "rule"}}}
    )
    assert publish(refused)["status"] == FAILED
    signed_in()
    failed, _ = fake(
        {
            **HAPPY,
            "Status": {
                "transactionStatus": {
                    "__typename": "FailedTransactionStatus",
                    "reason": "reverted",
                }
            },
        }
    )
    result = publish(failed)
    assert result["status"] == FAILED
    assert "reverted" in result["error"]


def test_a_post_that_never_indexes_is_needs_review(monkeypatch):
    monkeypatch.setattr(lens, "WAIT_TRIES", 3)
    signed_in()
    transport, _ = fake(
        {
            **HAPPY,
            "Status": {"transactionStatus": {"__typename": "PendingTransactionStatus"}},
        }
    )
    result = publish(transport)
    assert result["status"] == NEEDS_REVIEW
    assert TX in result["error"]


def test_a_read_by_hash_that_errors_while_indexing_is_retried(monkeypatch):
    signed_in()
    calls = {"n": 0}

    def read(request: httpx.Request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                200, json={"errors": [{"message": "unexpected number of rows"}]}
            )
        return {"post": post_node()}

    transport, _ = fake({**HAPPY, "Read": read})
    assert publish(transport)["status"] == PUBLISHED


def test_grove_refusal_posts_nothing():
    signed_in()
    transport, seen = fake({**HAPPY, "grove": {"storage_key": "x"}})
    assert publish(transport)["status"] == FAILED
    assert all(r.url.host == "api.grove.storage" for r in seen)


def _lost(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("gone", request=request)


@pytest.mark.parametrize(
    "status",
    [
        _lost,
        lambda request: httpx.Response(401),
        lambda request: httpx.Response(
            200,
            json={"errors": [{"message": "x", "extensions": {"code": "FORBIDDEN"}}]},
        ),
    ],
    ids=["connect-error", "401", "graphql-forbidden"],
)
def test_a_failed_status_read_after_the_post_needs_review(status):
    """Audit v2.0 A2: the post was sent, so a failed wait is never 'nothing sent'."""
    signed_in()
    transport, _ = fake({**HAPPY, "Status": status})
    result = publish(transport)
    assert result["status"] == NEEDS_REVIEW
    assert "nothing was sent" not in result["error"]


def test_a_lost_read_by_hash_keeps_waiting_then_needs_review(monkeypatch):
    monkeypatch.setattr(lens, "WAIT_TRIES", 2)
    signed_in()
    transport, _ = fake({**HAPPY, "Read": _lost})
    result = publish(transport)
    assert result["status"] == NEEDS_REVIEW
    assert "not readable yet" in result["error"]


def test_errors_beside_a_post_hash_are_not_a_refusal():
    """A5: the mutation returned a hash, so the post was made."""
    signed_in()
    answer = httpx.Response(
        200,
        json={
            "data": {"post": {"__typename": "PostResponse", "hash": TX}},
            "errors": [{"message": "field", "extensions": {"code": "SOMETHING"}}],
        },
    )
    transport, _ = fake({**HAPPY, "Post": answer})
    assert publish(transport)["status"] == PUBLISHED


@pytest.mark.parametrize(
    ("code", "expected"),
    [("SOMETHING_NEW", NEEDS_REVIEW), ("", NEEDS_REVIEW), ("BAD_USER_INPUT", FAILED)],
)
def test_an_unknown_error_code_on_the_post_is_unclear(code, expected):
    """A5: only codes that refuse before running make a mutation a refusal."""
    signed_in()
    error: dict[str, Any] = {"message": "hm"}
    if code:
        error["extensions"] = {"code": code}
    answer = httpx.Response(200, json={"data": None, "errors": [error]})
    transport, _ = fake({**HAPPY, "Post": answer})
    assert publish(transport)["status"] == expected


def test_concurrent_callers_renew_the_session_once():
    """B9: the refresh token rotates; a second renewal with it would be refused."""
    signed_in(access_exp=time.time() - 10)
    fresh = jwt(time.time() + 600)
    renewals: list[str] = []

    def renew(request: httpx.Request):
        token = json.loads(request.content)["variables"]["request"]["refreshToken"]
        renewals.append(token)
        if token != "refresh-1":
            return {"refresh": {"__typename": "ForbiddenError", "reason": "used"}}
        return {
            "refresh": {
                "__typename": "AuthenticationTokens",
                "accessToken": fresh,
                "refreshToken": "refresh-2",
                "idToken": "id-2",
            }
        }

    transport, _ = fake({"Refresh": renew})

    async def both() -> list[str]:
        async with apis.http_client(transport) as client:
            return list(
                await asyncio.gather(
                    lens.access_token(client), lens.access_token(client)
                )
            )

    assert asyncio.run(both()) == [fresh, fresh]
    assert renewals == ["refresh-1"]


# --- sign-in check -----------------------------------------------------------------
def me(signless: bool = True, sponsored: bool = True) -> dict[str, Any]:
    return {
        "me": {
            "isSignless": signless,
            "isSponsored": sponsored,
            "loggedInAs": {
                "__typename": "AccountOwned",
                "account": {"address": ACCOUNT, "username": {"localName": "me"}},
            },
        }
    }


def test_probe_is_green_only_when_signless_and_sponsored():
    signed_in()
    ok, _ = fake({"Me": me()})
    result = asyncio.run(apis.probe("lens", transport_override=ok))
    assert result["live"] is True and result["handle"] == "@me"
    off, _ = fake({"Me": me(signless=False)})
    result = asyncio.run(apis.probe("lens", transport_override=off))
    assert result["live"] is False and "signless is off" in result["reason"]
    unpaid, _ = fake({"Me": me(sponsored=False)})
    result = asyncio.run(apis.probe("lens", transport_override=unpaid))
    assert result["live"] is False and "not sponsored" in result["reason"]


# --- engagement --------------------------------------------------------------------
def test_metrics_map_upvotes_reposts_comments_quotes():
    transport, seen = fake(
        {
            "Stats": {
                "posts": {
                    "items": [
                        {
                            "__typename": "Post",
                            "id": POST_ID,
                            "stats": {
                                "comments": 2,
                                "reposts": 3,
                                "quotes": 1,
                                "upvotes": 7,
                            },
                        },
                        {"__typename": "Repost", "id": "r"},
                    ]
                }
            }
        }
    )

    async def run():
        async with apis.http_client(transport) as client:
            return await lens.CLIENT.metrics(client, [POST_ID])

    assert asyncio.run(run()) == {
        POST_ID: {"likes": 7, "reposts": 3, "replies": 2, "quotes": 1, "views": None}
    }
    assert json.loads(seen[0].content)["variables"]["request"]["filter"] == {
        "posts": [POST_ID]
    }


def test_inbox_reads_comments_mentions_and_quotes():
    signed_in()
    author = {"address": "0x22", "username": {"localName": "friend"}}
    transport, seen = fake(
        {
            "Notifications": {
                "notifications": {
                    "items": [
                        {
                            "__typename": "CommentNotification",
                            "id": "n1",
                            "comment": post_node(
                                id="c1",
                                slug="c1s",
                                author=author,
                                commentOn={"id": POST_ID},
                                metadata={"content": "nice"},
                            ),
                        },
                        {
                            "__typename": "MentionNotification",
                            "id": "n2",
                            "post": post_node(id="m1", slug="m1s", author=author),
                        },
                        {
                            "__typename": "QuoteNotification",
                            "id": "n3",
                            "quote": post_node(
                                id="q1", author=author, quoteOf={"id": POST_ID}
                            ),
                        },
                        {"__typename": "ReactionNotification", "id": "n4"},
                    ]
                }
            }
        }
    )

    async def run():
        async with apis.http_client(transport) as client:
            return await lens.CLIENT.inbox(client, [POST_ID])

    items = asyncio.run(run())
    assert [(i.kind, i.external_id, i.parent_id) for i in items] == [
        ("reply", "c1", POST_ID),
        ("mention", "m1", None),
        ("quote", "q1", POST_ID),
    ]
    assert items[0].author == "@friend" and items[0].text == "nice"
    assert items[0].url == "https://hey.xyz/posts/c1s"
    sent = json.loads(seen[0].content)["variables"]["request"]["filter"]
    assert sent["notificationTypes"] == ["COMMENTED", "MENTIONED", "QUOTED"]


# --- one-time login ----------------------------------------------------------------
def test_wallet_key_accepts_a_phrase_or_a_key_and_never_echoes_it():
    path = "m/44'/60'/0'/0/0"
    assert lens.wallet_key(TEST_PHRASE, path).address == TEST_ADDRESS
    assert lens.wallet_key(TEST_KEY, path).address == TEST_ADDRESS
    for bad in ("", "only three words", "zzzz " * 12):
        with pytest.raises(ValueError) as caught:
            lens.wallet_key(bad, path)
        assert "zzzz" not in str(caught.value)


def test_challenge_signature_recovers_to_the_wallet():
    from eth_account import Account
    from eth_account.messages import encode_defunct

    wallet = lens.wallet_key(TEST_KEY, "")
    signature = lens.sign_challenge(wallet, "Sign in to Lens")
    assert (
        Account.recover_message(
            encode_defunct(text="Sign in to Lens"), signature=signature
        )
        == TEST_ADDRESS
    )


def test_login_signs_the_challenge_as_owner_and_stores_the_session():
    wallet = lens.wallet_key(TEST_KEY, "")
    token = jwt(time.time() + 600)
    transport, seen = fake(
        {
            "Accounts": {
                "accountsAvailable": {
                    "items": [
                        {
                            "__typename": "AccountOwned",
                            "account": {
                                "address": ACCOUNT,
                                "owner": TEST_ADDRESS,
                                "username": {"localName": "me"},
                            },
                        }
                    ]
                }
            },
            "Challenge": {"challenge": {"id": "c-1", "text": "Sign in to Lens"}},
            "Authenticate": {
                "authenticate": {
                    "__typename": "AuthenticationTokens",
                    "accessToken": token,
                    "refreshToken": "r-1",
                    "idToken": "i-1",
                }
            },
        }
    )

    async def run():
        async with apis.http_client(transport) as client:
            found = await lens.accounts(client, wallet.address)
            return found, await lens.login(client, wallet, found[0])

    found, store = asyncio.run(run())
    assert found == [
        {"address": ACCOUNT, "owner": TEST_ADDRESS, "handle": "@me", "owned": True}
    ]
    challenge = json.loads(seen[1].content)["variables"]["request"]
    assert challenge == {
        "accountOwner": {
            "app": lens.PUBLIC_APP,
            "account": ACCOUNT,
            "owner": TEST_ADDRESS,
        }
    }
    signed = json.loads(seen[2].content)["variables"]["request"]
    assert signed["id"] == "c-1"
    assert signed["signature"] == lens.sign_challenge(wallet, "Sign in to Lens")
    assert store["refresh_token"] == "r-1" and store["account"] == ACCOUNT
    assert lens.read_store()["username"] == "@me"


def test_a_wrong_signer_is_refused_and_nothing_is_stored():
    wallet = lens.wallet_key(TEST_KEY, "")
    transport, _ = fake(
        {
            "Challenge": {"challenge": {"id": "c-1", "text": "t"}},
            "Authenticate": {
                "authenticate": {"__typename": "WrongSignerError", "reason": "nope"}
            },
        }
    )

    async def run():
        async with apis.http_client(transport) as client:
            account = {"address": ACCOUNT, "handle": "@me", "owned": True}
            await lens.login(client, wallet, account)

    with pytest.raises(apis.AuthError, match="nope"):
        asyncio.run(run())
    assert lens.read_store() == {}


def test_lens_app_address_overrides_the_public_app(monkeypatch):
    monkeypatch.setenv("LENS_APP_ADDRESS", "0x" + "9" * 40)
    assert lens.app_address() == "0x" + "9" * 40


# --- lens-login --external: the wallet app signs, no secret is typed ------------
def _external_transport(token: str):
    return fake(
        {
            "Accounts": {
                "accountsAvailable": {
                    "items": [
                        {
                            "__typename": "AccountManaged",
                            "account": {
                                "address": ACCOUNT,
                                "owner": "0x" + "1" * 40,
                                "username": {"localName": "me"},
                            },
                        }
                    ]
                }
            },
            "Challenge": {"challenge": {"id": "c-1", "text": "Sign in to Lens"}},
            "Authenticate": {
                "authenticate": {
                    "__typename": "AuthenticationTokens",
                    "accessToken": token,
                    "refreshToken": "r-1",
                    "idToken": "i-1",
                }
            },
        }
    )


def _run_external(transport, answers, monkeypatch):
    import argparse

    from autonomedia.cli.commands import apis as cli_apis

    replies = iter(answers)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(replies))
    args = argparse.Namespace(address=TEST_ADDRESS, account=None)

    async def run():
        async with apis.http_client(transport) as client:
            await cli_apis._lens_login_external(client, args)

    asyncio.run(run())


def test_external_sign_in_uses_the_pasted_signature_as_a_manager(monkeypatch):
    wallet = lens.wallet_key(TEST_KEY, "")  # stands in for the wallet app
    transport, seen = _external_transport(jwt(time.time() + 600))

    _run_external(
        transport, [lens.sign_challenge(wallet, "Sign in to Lens")], monkeypatch
    )

    challenge = json.loads(seen[1].content)["variables"]["request"]
    assert challenge["accountManager"]["manager"] == TEST_ADDRESS
    assert lens.read_store()["refresh_token"] == "r-1"


def test_external_sign_in_refuses_a_signature_from_another_wallet(monkeypatch):
    from eth_account import Account

    other = Account.create()
    transport, seen = _external_transport(jwt(time.time() + 600))

    with pytest.raises(SystemExit, match="nothing was sent"):
        _run_external(
            transport, [lens.sign_challenge(other, "Sign in to Lens")], monkeypatch
        )

    assert len(seen) == 2  # accounts and challenge; no authenticate
    assert lens.read_store() == {}


def test_a_malformed_signature_is_refused_before_sending():
    with pytest.raises(ValueError, match="not a valid message signature"):
        lens.signer_of("Sign in to Lens", "0x1234")


# --- images (M33) ------------------------------------------------------------------
def test_an_image_goes_to_grove_first_and_the_metadata_names_it():
    import io

    from PIL import Image as PILImage

    signed_in()
    out = io.BytesIO()
    PILImage.new("RGB", (60, 40), (1, 2, 3)).save(out, "PNG")
    picture = apis.Image(out.getvalue(), "image/png", 60, 40, "A dark box.")
    transport, seen = fake(HAPPY)
    result = asyncio.run(
        apis.publish(
            "lens", "hello lens", "k-1", image=picture, transport_override=transport
        )
    )
    assert result["status"] == PUBLISHED
    image_upload, metadata_upload = seen[0], seen[1]
    assert image_upload.headers["Content-Type"] == "image/png"
    assert image_upload.url.params["chain_id"] == "232"
    assert image_upload.content == picture.data  # already within the limits
    document = json.loads(metadata_upload.content)
    assert document["$schema"] == lens.IMAGE_SCHEMA
    assert document["lens"]["mainContentFocus"] == "IMAGE"
    assert document["lens"]["image"] == {
        "item": "lens://abc",
        "type": "image/png",
        "altTag": "A dark box.",
    }
    assert document["lens"]["content"] == "hello lens"


def test_a_failed_grove_image_upload_posts_nothing():
    import io

    from PIL import Image as PILImage

    signed_in()
    out = io.BytesIO()
    PILImage.new("RGB", (60, 40)).save(out, "PNG")
    picture = apis.Image(out.getvalue(), "image/png", 60, 40, "Box.")
    transport, seen = fake({**HAPPY, "grove": {"no": "uri"}})
    result = asyncio.run(
        apis.publish(
            "lens", "hello", "k-1", image=picture, transport_override=transport
        )
    )
    assert result["status"] == FAILED
    assert "Post" not in [
        operation(r) for r in seen if r.url.host != "api.grove.storage"
    ]


def test_a_renewal_in_another_process_is_waited_for_and_reused():
    """Audit v3.0 B2: the CLI or MCP renews while the app waits on the file lock."""
    import fcntl

    from autonomedia.apis import _http

    signed_in(access_exp=time.time() - 10)
    fresh = jwt(time.time() + 600)
    lock = _http.renewal_lock_path("lens")
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)  # the other process is renewing

    def other_process_finishes() -> None:
        lens.save_tokens(
            {"accessToken": fresh, "refreshToken": "refresh-2", "idToken": "id-2"}
        )
        os.close(fd)

    transport, seen = fake({})  # any Refresh request would be refused

    async def scenario() -> str:
        asyncio.get_running_loop().call_later(0.1, other_process_finishes)
        async with apis.http_client(transport) as client:
            return await lens.access_token(client)

    assert asyncio.run(scenario()) == fresh
    assert seen == []  # no second renewal with the spent refresh token
    assert lens.read_store()["refresh_token"] == "refresh-2"
