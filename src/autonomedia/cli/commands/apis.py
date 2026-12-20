"""API sign-in commands: Farcaster signer setup and Lens login (interactive)."""

import argparse
import asyncio
from typing import Any

from autonomedia.cli.commands.parsing import Subparsers

#: "0x" plus 40 hex characters.
ETH_ADDRESS_LENGTH = 42


async def _farcaster_signer(args: argparse.Namespace) -> None:
    import getpass
    import time

    from autonomedia import apis
    from autonomedia.apis import farcaster
    from autonomedia.core.config import settings

    if not settings.neynar_api_key:
        raise SystemExit("Set NEYNAR_API_KEY in .env first (dev.neynar.com).")
    async with apis.http_client() as client:
        current = settings.neynar_signer_uuid
        if current:
            found = await farcaster.signer(client, current)
            print(
                f"NEYNAR_SIGNER_UUID {current}: {found.get('status')}"
                f" (fid {found.get('fid')})"
            )
            if found.get("status") == "approved" or args.status:
                return
            if found.get("signer_approval_url"):
                print(
                    f"Approve it in the Farcaster app: {found['signer_approval_url']}"
                )
                return
        elif args.status:
            print("NEYNAR_SIGNER_UUID is not set.")
            return
        app_fid = args.app_fid or int(
            await asyncio.to_thread(
                input, "FID of the account that signs the request: "
            )
        )
        owner = await farcaster.user(client, app_fid)
        custody = str(owner.get("custody_address") or "").lower()
        print(f"Signing as @{owner.get('username')} (fid {app_fid}).")
        print("Its recovery phrase is read here, used once, and never stored or shown.")
        phrase = await asyncio.to_thread(getpass.getpass, "Recovery phrase (hidden): ")
        # Check the phrase before anything reaches Neynar.
        try:
            address = farcaster.phrase_address(phrase, args.path)
        except ValueError as exc:
            phrase = ""
            raise SystemExit(f"{exc}; nothing was sent.") from None
        if custody and address.lower() != custody:
            phrase = ""
            raise SystemExit(
                f"That phrase is not fid {app_fid}'s custody account ({address}); "
                "nothing was sent. Try --path if the wallet uses another account."
            )
        made = await farcaster.create_signer(client)
        deadline = int(time.time()) + 86_400
        try:
            signature, _ = farcaster.sign_key_request(
                phrase, app_fid, str(made["public_key"]), deadline, args.path
            )
        finally:
            phrase = ""
        registered = await farcaster.register_signer(
            client, str(made["signer_uuid"]), app_fid, deadline, signature
        )
        url = registered.get("signer_approval_url")
        print(
            f"\nOpen this on the phone with your Farcaster app and approve:\n  {url}\n"
        )
        print("Waiting for approval (Ctrl-C to stop; run this again to check)...")
        for _ in range(200):
            await asyncio.sleep(3)
            state = await farcaster.signer(client, str(made["signer_uuid"]))
            if state.get("status") == "approved":
                print(f"Approved for fid {state.get('fid')}. Add to .env:")
                print(f"  NEYNAR_SIGNER_UUID={made['signer_uuid']}")
                return
        print(
            "Not approved yet. When it is, add "
            f"NEYNAR_SIGNER_UUID={made['signer_uuid']}"
        )


def cmd_farcaster_signer(args: argparse.Namespace) -> None:
    """Create and approve the Farcaster signer Darkwire posts with (once)."""
    asyncio.run(_farcaster_signer(args))


async def _lens_status(client: Any) -> None:
    from autonomedia.apis import AuthError, lens

    store = lens.read_store()
    if not store.get("refresh_token"):
        print("Lens is not signed in.")
        return
    print(
        f"Signed in as {store.get('username') or store.get('account')} "
        f"(app {store.get('app')}, renewed {store.get('renewed')})."
    )
    try:
        print(
            f"Check: {await lens.CLIENT.verify(client)} can post (signless, sponsored)."
        )
    except AuthError as exc:
        print(f"Check: {exc}")


async def _lens_login(args: argparse.Namespace) -> None:
    from autonomedia import apis

    async with apis.http_client() as client:
        if args.status:
            await _lens_status(client)
            return
        if args.external:
            await _lens_login_external(client, args)
        else:
            await _lens_login_with_secret(client, args)
        await _lens_status(client)


async def _lens_pick_account(
    client: Any, address: str, wanted: str | None
) -> dict[str, Any]:
    """The Lens account ``address`` owns or manages (asks when there are several)."""
    from autonomedia.apis import lens

    found = await lens.accounts(client, address)
    if wanted:
        want = wanted.lower().lstrip("@")
        found = [
            a
            for a in found
            if want in (a["address"].lower(), a["handle"].lower().lstrip("@"))
        ]
    if not found:
        raise SystemExit(
            "This wallet owns or manages no Lens account"
            + (f" matching {wanted}" if wanted else "")
            + ". Add it as an account manager in your Lens app, or check the address."
        )
    if len(found) == 1:
        return found[0]
    for number, item in enumerate(found, 1):
        role = "owner" if item["owned"] else "manager"
        print(f"  {number}. {item['handle'] or item['address']} ({role})")
    pick = await asyncio.to_thread(input, "Which account? ")
    try:
        return found[int(pick) - 1]
    except (ValueError, IndexError):
        raise SystemExit("No such account; nothing was stored.") from None


async def _lens_login_external(client: Any, args: argparse.Namespace) -> None:
    """Sign in with a signature made in the operator's own wallet app.

    No recovery phrase or private key is typed into Darkwire: it prints Lens's
    sign-in message, the wallet signs it ("Sign message", EIP-191
    ``personal_sign``), and the pasted signature is checked against the
    address before it is sent.
    """
    from autonomedia.apis import lens

    address = (args.address or "").strip() or (
        await asyncio.to_thread(input, "Wallet address (0x...): ")
    ).strip()
    if not (address.startswith("0x") and len(address) == ETH_ADDRESS_LENGTH):
        raise SystemExit("That is not a wallet address (0x and 40 hex characters).")
    account = await _lens_pick_account(client, address, args.account)
    found = await lens.challenge(client, address, account)
    print(
        '\nSign this message in your wallet (its "Sign message" feature). It '
        "proves the address and cannot move funds or approve anything. Lens "
        "accepts the signature for a few minutes only.\n"
    )
    print("----- message -----")
    print(found["text"])
    print("----- end -----\n")
    signature = (await asyncio.to_thread(input, "Signature (0x...): ")).strip()
    try:
        signer = lens.signer_of(found["text"], signature)
    except ValueError as exc:
        raise SystemExit(f"{exc}; nothing was sent.") from None
    if signer.lower() != address.lower():
        raise SystemExit(
            f"That signature is from {signer}, not {address}; nothing was sent. "
            "Sign with the same wallet, and copy the message exactly."
        )
    await lens.authenticate(client, found["id"], signature, account)
    print(f"Signed in to {account['handle'] or account['address']}.")


async def _lens_login_with_secret(client: Any, args: argparse.Namespace) -> None:
    import getpass

    from autonomedia.apis import lens

    print(
        "The recovery phrase (or private key) of a wallet that owns or manages "
        "your Lens account is read here, used once to sign Lens's sign-in "
        "message, and never stored or shown. To type no secret at all, use "
        "--external; to keep your main wallet out of it, add a fresh wallet as "
        "an account manager in your Lens app and sign in with that one."
    )
    secret = await asyncio.to_thread(
        getpass.getpass, "Recovery phrase or private key (hidden): "
    )
    try:
        wallet = lens.wallet_key(secret, args.path)
    except ValueError as exc:
        raise SystemExit(f"{exc}; nothing was sent.") from None
    finally:
        secret = ""
    print(f"Wallet {wallet.address}")
    account = await _lens_pick_account(client, wallet.address, args.account)
    await lens.login(client, wallet, account)
    print(f"Signed in to {account['handle'] or account['address']}.")


def cmd_lens_login(args: argparse.Namespace) -> None:
    """Sign in to Lens once; Darkwire keeps the session renewed."""
    asyncio.run(_lens_login(args))


def add_farcaster_signer(subparsers: Subparsers) -> None:
    """Register ``farcaster-signer``."""
    signer_parser = subparsers.add_parser(
        "farcaster-signer",
        help="Create and approve the Farcaster signer Darkwire posts with (once)",
    )
    signer_parser.add_argument(
        "--app-fid", type=int, help="FID whose custody key signs (default: asked)"
    )
    signer_parser.add_argument(
        "--path",
        default="m/44'/60'/0'/0/0",
        help="HD path of the custody account in the recovery phrase",
    )
    signer_parser.add_argument(
        "--status", action="store_true", help="Only show the current signer status"
    )
    signer_parser.set_defaults(func=cmd_farcaster_signer)


def add_lens_login(subparsers: Subparsers) -> None:
    """Register ``lens-login``."""
    lens_parser = subparsers.add_parser(
        "lens-login",
        help="Sign in to Lens once with a wallet that owns or manages the account",
    )
    lens_parser.add_argument(
        "--account", help="Lens account to use (@name or address) if there are several"
    )
    lens_parser.add_argument(
        "--path",
        default="m/44'/60'/0'/0/0",
        help="HD path of the wallet account in the recovery phrase",
    )
    lens_parser.add_argument(
        "--external",
        action="store_true",
        help="Sign Lens's message in your own wallet app; no secret is typed here",
    )
    lens_parser.add_argument(
        "--address", help="With --external: the wallet address (default: asked)"
    )
    lens_parser.add_argument(
        "--status", action="store_true", help="Only show the stored session's state"
    )
    lens_parser.set_defaults(func=cmd_lens_login)
