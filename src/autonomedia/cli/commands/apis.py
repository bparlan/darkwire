"""API sign-in commands: Farcaster signer setup and Lens login (interactive)."""

import argparse
import asyncio
from typing import Any

from autonomedia.cli.commands.parsing import Subparsers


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
    import getpass

    from autonomedia import apis
    from autonomedia.apis import lens

    async with apis.http_client() as client:
        if args.status:
            await _lens_status(client)
            return
        print(
            "The recovery phrase (or private key) of the wallet that owns your Lens "
            "account is read here, used once to sign Lens's sign-in message, and "
            "never stored or shown."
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
        found = await lens.accounts(client, wallet.address)
        if args.account:
            want = args.account.lower().lstrip("@")
            found = [
                a
                for a in found
                if want in (a["address"].lower(), a["handle"].lower().lstrip("@"))
            ]
        if not found:
            raise SystemExit(
                "This wallet owns or manages no Lens account"
                + (f" matching {args.account}" if args.account else "")
                + ". Try --path if the wallet uses another account."
            )
        if len(found) > 1:
            for number, item in enumerate(found, 1):
                print(f"  {number}. {item['handle'] or item['address']}")
            pick = await asyncio.to_thread(input, "Which account? ")
            try:
                account = found[int(pick) - 1]
            except (ValueError, IndexError):
                raise SystemExit("No such account; nothing was stored.") from None
        else:
            account = found[0]
        await lens.login(client, wallet, account)
        print(f"Signed in to {account['handle'] or account['address']}.")
        await _lens_status(client)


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
        help="Sign in to Lens once with the wallet that owns the account",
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
        "--status", action="store_true", help="Only show the stored session's state"
    )
    lens_parser.set_defaults(func=cmd_lens_login)
