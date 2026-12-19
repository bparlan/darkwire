#!/usr/bin/env python3
"""CLI entry point for Autonomedia operations.

Provides commands for:
  - Running the scheduler
  - Initializing the database
  - Connecting and revoking platform sessions
  - Checking whether a recorded session is still accepted
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from autonomedia.browser.connect import connect, revoke
from autonomedia.browser.health import check_all
from autonomedia.core import backup, first_post, retention, sessions
from autonomedia.core.config import CONNECTABLE_PLATFORMS, load_settings, registry
from autonomedia.core.database import (
    archive_idea,
    get_idea,
    init_db,
    pause_content,
    pause_idea,
    pause_platform,
    resume_content,
    resume_idea,
    resume_platform,
    set_idea_kind,
    unarchive_idea,
)
from autonomedia.core.idea_kind import KINDS, effective_max_gap_days
from autonomedia.core.instance import AlreadyRunning, instance_lock
from autonomedia.core.logging import configure_logging
from autonomedia.publish import PublishError, record_link, run_publish
from autonomedia.scheduler import (
    halt_scheduler,
    reset_halt,
    run_standalone,
    schedule_view,
    select_next,
)
from autonomedia.stats import DEFAULT_DAYS as DEFAULT_STATS_DAYS
from autonomedia.stats import collect as collect_stats


def cmd_init_db(args: argparse.Namespace) -> None:
    """Initialize the database schema."""
    print("Initializing database...")
    conn = init_db()
    print(f"Database initialized. Connection: {conn}")
    conn.close()


def cmd_scheduler(args: argparse.Namespace) -> None:
    """Run the content scheduler; off unless ``SCHEDULER_MODE`` says otherwise."""
    print("Starting Autonomedia scheduler...")
    run_standalone(mode=args.mode)


def cmd_connect(args: argparse.Namespace) -> None:
    """Log in once, record the session and mark the platform connected."""
    window = {} if args.wait_seconds is None else {"wait_seconds": args.wait_seconds}
    record = asyncio.run(connect(args.platform, handle=args.handle, **window))
    print(
        f"{record['platform']}: {record['status']} as {record['handle']} "
        f"(verified {record['verified_at']})"
    )


def cmd_revoke(args: argparse.Namespace) -> None:
    """Wipe a platform profile and return it to uninitialized."""
    if not args.yes:
        answer = input(f"Revoke {args.platform} and wipe its local profile? [y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            print("cancelled")
            return
    record = revoke(args.platform)
    print(f"{record['platform']}: {record['status']} (profile deleted)")


def cmd_health(args: argparse.Namespace) -> None:
    """Probe each connected profile against its platform, changing nothing."""
    results = asyncio.run(check_all(platforms=args.platforms or None))
    sessions.record_probes(results)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for result in results:
            verdict = {True: "live", False: "needs refresh"}.get(
                result["live"], "unknown"
            )
            print(f"{result['platform']:<14} {verdict:<14} {result['reason']}")
    if any(result["live"] is False for result in results):
        sys.exit(1)


def cmd_import_csv(args: argparse.Namespace) -> None:
    """Load the exported idea CSV once, leaving published state untouched."""
    from autonomedia.ingestion.csv_import import import_csv

    report = import_csv(args.csv, batch_id=args.batch, dry_run=args.dry_run)
    print(json.dumps(report, indent=2))


def cmd_generate_drafts(args: argparse.Namespace) -> None:
    """Write every missing idea/platform draft; stored drafts are never replaced."""
    from autonomedia.content.generate import generate_drafts

    report = asyncio.run(generate_drafts(dry_run=args.dry_run))
    print(json.dumps(report, indent=2))


def _pause_target(args: argparse.Namespace, resume: bool) -> str:
    """Pause or resume exactly one content, idea or platform scope."""
    if args.platform:
        if resume:
            resume_platform(args.platform)
        else:
            pause_platform(args.platform)
        return f"platform {args.platform}"
    if args.idea:
        if resume:
            resume_idea(args.idea)
        else:
            pause_idea(args.idea)
        return f"idea {args.idea}"
    if resume:
        resume_content(args.target)
    else:
        pause_content(args.target)
    return f"content {args.target}"


def cmd_pause(args: argparse.Namespace) -> None:
    """Pause one content, idea or platform scope."""
    print(f"paused {_pause_target(args, resume=False)}")


def cmd_resume(args: argparse.Namespace) -> None:
    """Resume one content, idea or platform scope."""
    print(f"resumed {_pause_target(args, resume=True)}")


def cmd_kind(args: argparse.Namespace) -> None:
    """Show or set an idea's kind (one_shot or recurring) and longest gap."""
    init_db()
    if args.kind is None:
        idea = get_idea(args.idea_id)
    else:
        if args.max_gap is not None and args.default_gap:
            sys.exit("give --max-gap or --default-gap, not both")
        if args.max_gap is not None and args.max_gap <= 0:
            sys.exit("--max-gap must be more than 0 days")
        if args.max_gap is not None or args.default_gap:
            idea = set_idea_kind(args.idea_id, args.kind, args.max_gap)
        else:
            idea = set_idea_kind(args.idea_id, args.kind)
    if idea is None:
        sys.exit(f"idea {args.idea_id} not found")
    gap = effective_max_gap_days(idea)
    own = "" if idea["max_gap_days"] is None else " (its own)"
    line = f"{idea['id']}: {idea['kind']}"
    if gap is not None:
        line += f", at least every {gap:g} days on each platform{own}"
    print(line)


def cmd_archive(args: argparse.Namespace) -> None:
    """Archive an idea (or bring it back with --undo); nothing is deleted."""
    init_db()
    idea = (unarchive_idea if args.undo else archive_idea)(args.idea_id)
    if idea is None:
        sys.exit(f"idea {args.idea_id} not found")
    if idea["archived_at"]:
        when = idea["archived_at"]
        print(f"{idea['id']}: archived at {when} (drafts and history kept)")
    else:
        print(f"{idea['id']}: back from the archive")


def cmd_reserve(args: argparse.Namespace) -> None:
    """Show the rewrite reserve; --run writes due variants now (calls the model)."""
    from autonomedia import reserve
    from autonomedia.worker import run_cycle

    init_db()
    if args.run:
        ran = asyncio.run(run_cycle())
        print(f"ran {ran} job(s)")
    state = reserve.status()
    if args.json:
        print(json.dumps(state, indent=2, default=str))
        return
    print(
        f"reserve {state['reserve']} per recurring idea and platform; "
        f"{state['used_last_hour']}/{state['per_hour']} rewrites this hour"
    )
    if state["paused_reason"]:
        print(f"paused: {state['paused_reason']}")
    print(f"missing {state['missing']} variant(s) over {len(state['short'])} pair(s)")
    for row in state["short"][:OVERDUE_LINES]:
        print(
            f"  {row['platform']:<15}{row['have']}/{state['reserve']}  "
            f"{row['topic']} ({row['idea_id']})"
        )
    if len(state["short"]) > OVERDUE_LINES:
        print(f"  … and {len(state['short']) - OVERDUE_LINES} more (--json lists all)")
    print(f"queued jobs: {len(state['queued'])}")


def cmd_checks(args: argparse.Namespace) -> None:
    """Print the mechanical checks (P4.2) for one stored draft."""
    from autonomedia.reserve import draft_checks

    init_db()
    result = draft_checks(args.content_id)
    if result is None:
        sys.exit(f"content {args.content_id} not found")
    for check in result["checks"]:
        mark = "ok  " if check["ok"] else "FAIL"
        print(f"{mark} {check['name']:<7}{check['detail']}")
    if not result["ok"]:
        sys.exit(1)


def cmd_review(args: argparse.Namespace) -> None:
    """List drafts awaiting review with their checks (read-only)."""
    from autonomedia.review import queue

    init_db()
    items = queue(args.idea)
    if args.json:
        print(json.dumps(items, indent=2, default=str))
        return
    print(f"{len(items)} draft(s) awaiting review")
    for item in items:
        failed = [c["name"] for c in item["checks"] if not c["ok"]]
        verdict = "pass" if not failed else "FAIL " + ",".join(failed)
        print(
            f"  {item['id']}  {item['platform']:<15}{item['spec_id']:<5}"
            f"{verdict:<20}{item['idea_topic']} ({item['idea_id']})"
        )


def cmd_reject(args: argparse.Namespace) -> None:
    """Reject one draft in review; approving it later undoes this."""
    from autonomedia.core.database import ContentNotRejectable, reject_content

    init_db()
    try:
        row = reject_content(args.content_id)
    except ContentNotRejectable as exc:
        sys.exit(str(exc))
    if row is None:
        sys.exit(f"content {args.content_id} not found")
    print(f"{row['id']}: rejected (kept; the reserve writes a fresh variant)")


def cmd_approve_passing(args: argparse.Namespace) -> None:
    """Approve every queued draft of one idea whose checks all pass."""
    from autonomedia.review import approve_passing

    init_db()
    if get_idea(args.idea_id) is None:
        sys.exit(f"idea {args.idea_id} not found")
    result = approve_passing(args.idea_id)
    print(f"approved {len(result['approved'])}, skipped {len(result['skipped'])}")
    for skip in result["skipped"]:
        print(f"  skipped {skip['id']} {skip['platform']}: {', '.join(skip['failed'])}")


def cmd_forecast(args: argparse.Namespace) -> None:
    """Print what the scheduler would post over the next days (reads only)."""
    from autonomedia.forecast import forecast

    init_db()
    result = asyncio.run(forecast(args.days))
    if args.json:
        print(json.dumps(result, indent=2))
        return
    print(
        f"next {result['days']} day(s) from {result['start']} "
        f"(mode {result['scheduler_mode']}, windows {result['windows']}, "
        f"{result['timezone']})"
    )
    print(f"assumes {result['assumes']}")
    for pick in result["picks"]:
        owed = pick["overdue_days"]
        why = (
            ""
            if owed is None
            else (
                "  owes first post" if owed == "never shown" else f"  overdue {owed} d"
            )
        )
        print(
            f"  {pick['at']}  {pick['platform']:<15}{pick['idea_topic']} "
            f"({pick['idea_id']}){why}"
        )
    if not result["picks"]:
        print("  nothing would post")


def cmd_redraft_strays(args: argparse.Namespace) -> None:
    """Redraft every live draft that tags an account not in the Brand Ledger.

    Each exact variant is redrafted (an approved one goes back to review);
    nothing is posted. ``--dry-run`` only lists them.
    """
    from autonomedia.content.drafts import rerender_draft
    from autonomedia.content.mentions import stray_drafts, stray_mentions

    init_db()
    found = stray_drafts()
    print(f"{len(found)} draft(s) tag accounts that are not in the Brand Ledger")
    if args.dry_run or not found:
        for row in found:
            print(
                f"  {row['idea_id']:<22}{row['platform']:<16}{' '.join(row['strays'])}"
            )
        return

    async def run() -> tuple[int, list[str]]:
        done, failed = 0, []
        for row in found:
            idea = get_idea(row["idea_id"])
            label = f"{row['idea_id']} {row['platform']}"
            if idea is None:
                failed.append(f"{label}: idea not found")
                continue
            try:
                draft = await rerender_draft(idea, row["platform"], replaces=row["id"])
            except Exception as exc:  # noqa: BLE001 - report and carry on
                failed.append(f"{label}: {exc}")
                print(f"  ✗ {label}: {exc}")
                continue
            left = stray_mentions(draft["body"], row["platform"])
            done += 1
            print(
                f"  ✓ {label} -> {draft['spec_id']} ({draft['provider']})"
                + (f"  still: {' '.join(left)}" if left else "")
            )
        return done, failed

    done, failed = asyncio.run(run())
    print(f"redrafted {done}, failed {len(failed)}; nothing was posted")
    if failed:
        sys.exit(1)


ALERT_ITEMS_SHOWN = 5


def cmd_alerts(args: argparse.Namespace) -> None:
    """Print the alert rules that hold now; exit 1 when any is an error."""
    from autonomedia import alerts

    init_db()
    if args.rules:
        for rule in alerts.rules():
            print(f"  {rule['key']:<24}{rule['level']:<9}{rule['summary']}")
        return
    found = alerts.active()
    if args.json:
        print(json.dumps(found, indent=2))
    elif not found:
        print("no alerts")
    for alert in [] if args.json else found:
        print(f"  [{alert['level']}] {alert['title']}")
        print(f"      {alert['rule']}: {alert['detail']}")
        for item in alert["items"][:ALERT_ITEMS_SHOWN]:
            print(f"      {item['idea_id']}  {item['topic']}")
        if len(alert["items"]) > ALERT_ITEMS_SHOWN:
            hidden = len(alert["items"]) - ALERT_ITEMS_SHOWN
            print(f"      +{hidden} more (--json for all)")
    if any(alert["level"] == "error" for alert in found):
        sys.exit(1)


def _print_run(run: dict[str, Any]) -> None:
    stats = run.get("source_stats") or {}
    print(
        f"run {run['id']}  {run['status']}  {run.get('created_at', '')[:16]}  "
        f"method={run.get('method') or '-'}  topics={len(run.get('topics', []))}  "
        f"items={run.get('item_count', 0)}"
    )
    for key, stat in (stats.get("sources") or {}).items():
        state = f"{stat['items']} items" if stat["ok"] else f"FAILED {stat['error']}"
        print(f"  {key:<15}{state}")
    for topic in run.get("topics", []):
        brands = f"  [{', '.join(topic['brand_keys'])}]" if topic["brand_keys"] else ""
        print(f"  #{topic['id']} {topic['title']}{brands}")
        if topic["context"]:
            print(f"      {topic['context']}")
        for item in topic["items"][:3]:
            print(f"      - ({item['source']}) {item['title']}")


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


def cmd_research(args: argparse.Namespace) -> None:
    """Run hot-topic research now, or list and show archived runs."""
    from autonomedia.core import jobs
    from autonomedia.research import pipeline, store

    init_db()
    if args.action == "list":
        runs = store.list_runs(args.limit)
        if args.json:
            print(json.dumps(runs, indent=2))
            return
        for run in runs:
            print(
                f"  {run['id']:>4}  {run['created_at'][:16]}  {run['status']:<8}"
                f"{run['topic_count']:>3} topics {run['item_count']:>4} items"
            )
        if not runs:
            print("no research runs yet")
        return
    if args.action == "show":
        if args.run_id is None:
            raise SystemExit("research show needs a run id")
        detail = store.run_detail(args.run_id)
        if detail is None:
            raise SystemExit(f"no research run {args.run_id}")
        print(json.dumps(detail, indent=2) if args.json else "", end="")
        if not args.json:
            _print_run(detail)
        return
    run, _created = pipeline.queue_run()
    # Claim the run's job as the worker would, so the app never runs it twice.
    while (job := jobs.claim_next(pipeline.JOB_KIND)) is not None:
        if int(job["payload"]["run_id"]) == run["id"]:
            break
        asyncio.run(pipeline.handle(job))  # an older leftover; finished ones skip
        jobs.finish(job["id"])
    if job is None:
        print(f"run {run['id']} is already running in the app; see Topics")
        return
    print(f"research run {run['id']}: reading sources…")
    asyncio.run(pipeline.run(run["id"]))
    jobs.finish(job["id"])
    detail = store.run_detail(run["id"])
    assert detail is not None
    _print_run(detail)
    if detail["status"] == store.FAILED:
        sys.exit(1)


def cmd_halt(args: argparse.Namespace) -> None:
    """Halt everything, or one platform with ``--platform``, with a reason."""
    halt_scheduler(args.reason, args.platform)
    scope = args.platform or "all platforms"
    print(f"halted ({scope}): {args.reason}")


def cmd_clear_halt(args: argparse.Namespace) -> None:
    """Clear one platform's halt (``--platform``) or the global halt."""
    reset_halt(args.platform)
    print(f"halt cleared ({args.platform or 'global'})")


def cmd_schedule(args: argparse.Namespace) -> None:
    """Print the queue and the next due content without publishing."""
    view = schedule_view()
    payload = {**view, "selected": select_next(view)}
    if args.json:
        print(json.dumps(payload, indent=2))
        return
    print(
        f"mode={view['mode']} halted={view['halted']!r} "
        f"platform_halts={view['platform_halts']!r} rows={len(view['rows'])}"
    )
    window = view["window"]
    if window["always"]:
        print("posting window: any time")
    elif window["open"]:
        zone = window["timezone"]
        print(f"posting window: open until {window['closes_at']} ({zone})")
    else:
        zone = window["timezone"]
        print(f"posting window: closed; opens {window['opens_at']} ({zone})")
    for row in view["rows"]:
        state = f"#{row['rank']}" if row["rank"] else row["blocked_reason"]
        owed = row["overdue_days"]
        if owed is not None:
            owes = owed == "never shown"
            state += " (owes first post)" if owes else f" (overdue {owed} d)"
        print(
            f"{row['platform']:<14} {row['content_id'][:12]:<12} "
            f"due {row['next_due']}  {state}"
        )


def cmd_first_post(args: argparse.Namespace) -> None:
    """Show the supervised first-post checklist; confirm or withdraw it."""
    if args.confirm or args.undo is not None:
        if not args.platform:
            sys.exit("name the platform to confirm or withdraw")
        if args.confirm:
            try:
                record = first_post.confirm(args.platform)
            except first_post.NotReady as exc:
                sys.exit(str(exc))
            print(f"{args.platform}: confirmed ({record['url']})")
            print("it may now publish by itself when the scheduler is live")
        else:
            first_post.unconfirm(args.platform, reason=args.undo)
            print(f"{args.platform}: confirmation withdrawn; manual posts only")
    checklists = (
        [first_post.checklist(args.platform)]
        if args.platform
        else first_post.all_checklists()
    )
    for item in checklists:
        state = "confirmed" if item["confirmed"] else f"next: {item['next']}"
        print(f"{item['platform']} ({state})")
        for step in item["steps"]:
            mark = "x" if step["done"] else " "
            extra = f"  {step['evidence']}" if step["evidence"] else ""
            print(f"  [{mark}] {step['label']:<22}{step['detail']}{extra}")
        if item["next"] and item["next"] != "confirmed":
            nxt = next(s for s in item["steps"] if s["key"] == item["next"])
            print(f"      -> {nxt['help']}")


def cmd_retention(args: argparse.Namespace) -> None:
    """Archive old events and delete old screenshots now (or only count)."""
    result = retention.run(dry_run=args.dry_run)
    prefix = "dry run: would archive" if args.dry_run else "archived"
    shots = result["screenshots_deleted"]
    print(
        f"{prefix} {result['events_archived']} events older than "
        f"{result['events_days']} days; "
        f"{'would delete' if args.dry_run else 'deleted'} {shots} "
        f"screenshot{'s' if shots != 1 else ''} older than "
        f"{result['screenshots_days']} days "
        f"({result['bytes_freed'] // 1024} KiB); "
        f"kept {result['screenshots_kept_as_proof']} as proof of a published post"
    )
    for path in result["archive_files"]:
        print(f"  archive: {path}")


OVERDUE_LINES = 20


def cmd_stats(args: argparse.Namespace) -> None:
    """Print posting and publishing statistics; reads only."""
    payload = collect_stats(days=args.days)
    if args.json:
        print(json.dumps(payload, indent=2))
        return
    totals = payload["totals"]
    print(
        f"last {payload['days']} days ({payload['timezone']}): "
        f"{totals['posts']} posts, {totals['attempts']} attempts, "
        f"{totals['ambiguous']} ambiguous, {totals['probe_refusals']} probe refusals, "
        f"queue {totals['queue']}"
    )
    print(
        f"{'platform':<15}{'posts':>6}{'ok/att':>8}{'proof s':>9}"
        f"{'queue':>7}{'fresh':>7}{'runway d':>10}{'recurring':>11}"
    )
    for row in payload["platforms"]:
        proof = row["proof_seconds"]["median"]
        recurring = row["recurring"]
        print(
            f"{row['platform']:<15}{row['posts']:>6}"
            f"{row['outcomes']['published']:>4}/{row['attempts']:<3}"
            f"{'—' if proof is None else proof:>9}"
            f"{row['queue']:>7}{row['fresh']:>7}"
            f"{'—' if row['runway_days'] is None else row['runway_days']:>10}"
            f"{recurring['within']:>6}/{recurring['targets']:<4}"
        )
    overdue = payload["recurring"]["overdue"]
    if overdue:
        window = payload["recurring"]["window_days"]
        print(f"recurring overdue ({len(overdue)}, default gap {window:g} days):")
        for row in overdue[:OVERDUE_LINES]:
            days = row["days_since"]
            since = "never" if days is None else f"{days}d ago"
            idea = f"{row['topic']} ({row['idea_id']})"
            print(f"  {row['platform']:<15}{since:<11}{idea}")
        if len(overdue) > OVERDUE_LINES:
            print(f"  … and {len(overdue) - OVERDUE_LINES} more (--json lists all)")


def cmd_publish(args: argparse.Namespace) -> None:
    """Publish one approved content explicitly; this clicks Publish."""
    if not args.yes:
        again = " AGAIN (same text, already published)" if args.repost else ""
        answer = input(f"Publish content {args.content_id}{again} now? [y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            print("cancelled")
            return
    result = asyncio.run(run_publish(args.content_id, "cli", repost=args.repost))
    print(json.dumps(result, indent=2))


def cmd_record_link(args: argparse.Namespace) -> None:
    """Give a needs_review or published attempt its real post link."""
    try:
        result = record_link(args.content_id, args.attempt_id, args.url)
    except PublishError as exc:
        sys.exit(str(exc))
    was = result["was_url"] or result["was_status"]
    print(f"{result['platform']} attempt {result['attempt_id']}: {result['url']}")
    print(f"  was: {was}")
    if result["was_status"] != "published":
        print("  if the platform is still halted, clear it when you are ready")


def _cli_value(text: str) -> object:
    """JSON when it parses (numbers, true, {...}); otherwise the raw text."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def cmd_settings(args: argparse.Namespace) -> None:
    """List, read, change or reset operator settings (same rules as the UI)."""
    try:
        if args.action == "set":
            registry.save({args.key: _cli_value(args.value)})
        elif args.action == "reset":
            registry.reset(args.key)
    except registry.SettingsError as exc:
        for key, reason in exc.errors.items():
            print(f"{key}: {reason}", file=sys.stderr)
        sys.exit(2)
    except KeyError:
        print(f"{args.key}: unknown setting", file=sys.stderr)
        sys.exit(2)
    rows = registry.describe()["settings"]
    if args.key:
        rows = [row for row in rows if row["key"] == args.key]
        if not rows:
            print(f"{args.key}: unknown setting", file=sys.stderr)
            sys.exit(2)
    for row in rows:
        value = json.dumps(row["value"])
        print(f"{row['key']:<30} {value:<40} {row['source']}")


def cmd_backup(args: argparse.Namespace) -> None:
    """Create, list or restore verified database backups."""
    if args.action == "list":
        for path in backup.list_backups():
            print(f"{path.stat().st_size:>10}  {path}")
        return
    if args.action == "create":
        print(backup.create("manual"))
        return
    if not args.path:
        print("restore needs the backup file path (see: backup list)", file=sys.stderr)
        sys.exit(2)
    try:
        # Swapping the file under a running app would corrupt its view.
        with instance_lock(role="restore"):
            safety = backup.restore(Path(args.path))
    except AlreadyRunning as exc:
        print(f"{exc}; stop it before restoring.", file=sys.stderr)
        sys.exit(1)
    except backup.BackupError as exc:
        print(f"restore refused: {exc}", file=sys.stderr)
        sys.exit(2)
    print(f"restored {args.path}; the previous database is saved as {safety}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autonomedia", description="Autonomedia CLI")
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    init_parser = subparsers.add_parser(
        "init-db", help="Initialize the database schema"
    )
    init_parser.set_defaults(func=cmd_init_db)

    run_parser = subparsers.add_parser(
        "run",
        aliases=("scheduler",),
        help="Run the content scheduler",
    )
    run_parser.add_argument(
        "--mode",
        choices=("off", "dry", "live"),
        default=None,
        help="Override SCHEDULER_MODE for this run",
    )
    run_parser.set_defaults(func=cmd_scheduler)

    schedule_parser = subparsers.add_parser(
        "schedule", help="Print the queue and the next due content"
    )
    schedule_parser.add_argument(
        "--json", action="store_true", help="Print the full view as JSON"
    )
    schedule_parser.set_defaults(func=cmd_schedule)

    for name, handler in (("pause", cmd_pause), ("resume", cmd_resume)):
        action = subparsers.add_parser(name, help=f"{name.title()} one scope")
        action.add_argument("target", nargs="?", default="")
        action.add_argument("--idea", default=None, help="Idea id instead of content")
        action.add_argument(
            "--platform", default=None, help="Platform instead of content"
        )
        action.set_defaults(func=handler)

    halt_parser = subparsers.add_parser("halt", help="Stop the scheduler explicitly")
    halt_parser.add_argument("reason", help="Why the scheduler must stop")
    halt_parser.add_argument(
        "--platform", choices=sorted(CONNECTABLE_PLATFORMS), help="Halt only this one"
    )
    halt_parser.set_defaults(func=cmd_halt)

    clear_parser = subparsers.add_parser("clear-halt", help="Clear the halt flag")
    clear_parser.add_argument(
        "--platform",
        choices=sorted(CONNECTABLE_PLATFORMS),
        help="Clear only this platform's halt (default: the global halt)",
    )
    clear_parser.set_defaults(func=cmd_clear_halt)

    first_post_parser = subparsers.add_parser(
        "first-post", help="Supervised first post per platform (checklist)"
    )
    first_post_parser.add_argument(
        "platform", nargs="?", choices=sorted(CONNECTABLE_PLATFORMS)
    )
    first_post_parser.add_argument(
        "--confirm",
        action="store_true",
        help="You looked at the published post: allow automatic publishing",
    )
    first_post_parser.add_argument(
        "--undo", metavar="REASON", help="Withdraw the confirmation (manual only)"
    )
    first_post_parser.set_defaults(func=cmd_first_post)

    retention_parser = subparsers.add_parser(
        "retention", help="Archive old events, delete old screenshots"
    )
    retention_parser.add_argument(
        "--dry-run", action="store_true", help="Only count what would go"
    )
    retention_parser.set_defaults(func=cmd_retention)

    stats_parser = subparsers.add_parser(
        "stats", help="Posts per day, outcomes, queue, runway, recurring"
    )
    stats_parser.add_argument(
        "--days", type=int, default=DEFAULT_STATS_DAYS, help="Window in days"
    )
    stats_parser.add_argument("--json", action="store_true", help="Print JSON")
    stats_parser.set_defaults(func=cmd_stats)

    publish_parser = subparsers.add_parser(
        "publish", help="Publish one approved content (explicit, clicks Publish)"
    )
    publish_parser.add_argument("content_id")
    publish_parser.add_argument(
        "--yes", action="store_true", help="Skip the confirmation prompt"
    )
    publish_parser.add_argument(
        "--repost",
        action="store_true",
        help="Post this same text again although it is already published",
    )
    publish_parser.set_defaults(func=cmd_publish)

    kind_parser = subparsers.add_parser(
        "kind", help="Show or set an idea's kind: one_shot or recurring"
    )
    kind_parser.add_argument("idea_id")
    kind_parser.add_argument("kind", nargs="?", choices=KINDS)
    kind_parser.add_argument(
        "--max-gap",
        type=float,
        metavar="DAYS",
        help="Recurring: the idea's own longest gap between appearances",
    )
    kind_parser.add_argument(
        "--default-gap",
        action="store_true",
        help="Recurring: drop the idea's own gap and follow the setting",
    )
    kind_parser.set_defaults(func=cmd_kind)

    archive_parser = subparsers.add_parser(
        "archive", help="Archive an idea instead of deleting it (--undo brings it back)"
    )
    archive_parser.add_argument("idea_id")
    archive_parser.add_argument(
        "--undo", action="store_true", help="Bring the archived idea back"
    )
    archive_parser.set_defaults(func=cmd_archive)

    reserve_parser = subparsers.add_parser(
        "reserve", help="Show the rewrite reserve per recurring idea and platform"
    )
    reserve_parser.add_argument(
        "--run", action="store_true", help="Write due variants now (calls the model)"
    )
    reserve_parser.add_argument("--json", action="store_true", help="Print JSON")
    reserve_parser.set_defaults(func=cmd_reserve)

    checks_parser = subparsers.add_parser(
        "checks", help="Run the mechanical checks on one stored draft"
    )
    checks_parser.add_argument("content_id")
    checks_parser.set_defaults(func=cmd_checks)

    review_parser = subparsers.add_parser(
        "review", help="List drafts awaiting review with their checks"
    )
    review_parser.add_argument("--idea", help="Only this idea's drafts")
    review_parser.add_argument("--json", action="store_true", help="Print JSON")
    review_parser.set_defaults(func=cmd_review)

    reject_parser = subparsers.add_parser(
        "reject", help="Reject one draft in review (kept; approving undoes it)"
    )
    reject_parser.add_argument("content_id")
    reject_parser.set_defaults(func=cmd_reject)

    passing_parser = subparsers.add_parser(
        "approve-passing",
        help="Approve every queued draft of an idea whose checks all pass",
    )
    passing_parser.add_argument("idea_id")
    passing_parser.set_defaults(func=cmd_approve_passing)

    forecast_parser = subparsers.add_parser(
        "forecast", help="What the scheduler would post over the next days"
    )
    forecast_parser.add_argument("--days", type=int, default=7)
    forecast_parser.add_argument("--json", action="store_true", help="Print JSON")
    forecast_parser.set_defaults(func=cmd_forecast)

    strays_parser = subparsers.add_parser(
        "redraft-strays",
        help="Redraft drafts that tag accounts not in the Brand Ledger",
    )
    strays_parser.add_argument("--dry-run", action="store_true", help="Only list them")
    strays_parser.set_defaults(func=cmd_redraft_strays)

    alerts_parser = subparsers.add_parser(
        "alerts", help="Alert rules that hold now (exit 1 on an error)"
    )
    alerts_parser.add_argument("--json", action="store_true", help="Print JSON")
    alerts_parser.add_argument("--rules", action="store_true", help="List the rules")
    alerts_parser.set_defaults(func=cmd_alerts)

    research_parser = subparsers.add_parser(
        "research",
        help="Hot topics: run research now (reads public feeds), list or show runs",
    )
    research_parser.add_argument(
        "action", nargs="?", default="list", choices=("run", "list", "show")
    )
    research_parser.add_argument("run_id", nargs="?", type=int)
    research_parser.add_argument("--limit", type=int, default=20)
    research_parser.add_argument("--json", action="store_true", help="Print JSON")
    research_parser.set_defaults(func=cmd_research)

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

    link_parser = subparsers.add_parser(
        "record-link",
        help="Record the real link of a posted attempt (needs review or wrong link)",
    )
    link_parser.add_argument("content_id")
    link_parser.add_argument("attempt_id", type=int)
    link_parser.add_argument("url", help="The post's own address, from the platform")
    link_parser.set_defaults(func=cmd_record_link)

    connect_parser = subparsers.add_parser(
        "connect", help="Log in to a platform once and record its session"
    )
    connect_parser.add_argument("platform", choices=CONNECTABLE_PLATFORMS)
    connect_parser.add_argument(
        "--handle", default=None, help="Account handle; prompted when omitted"
    )
    connect_parser.add_argument(
        "--wait-seconds",
        type=float,
        default=None,
        help="How long to wait for the operator's sign-in (default 900)",
    )
    connect_parser.set_defaults(func=cmd_connect)

    revoke_parser = subparsers.add_parser(
        "revoke", help="Wipe a platform profile and forget its session"
    )
    revoke_parser.add_argument("platform", choices=CONNECTABLE_PLATFORMS)
    revoke_parser.add_argument(
        "--yes", action="store_true", help="Skip the confirmation prompt"
    )
    revoke_parser.set_defaults(func=cmd_revoke)

    health_parser = subparsers.add_parser(
        "health", help="Probe the connected profiles against their platforms"
    )
    health_parser.add_argument(
        "platforms",
        nargs="*",
        choices=CONNECTABLE_PLATFORMS,
        help="Platforms to check (default: all connectable)",
    )
    health_parser.add_argument(
        "--json", action="store_true", help="Print the verdicts as JSON"
    )
    health_parser.set_defaults(func=cmd_health)

    import_parser = subparsers.add_parser(
        "import", help="Import an exported idea CSV as local draft ideas"
    )
    import_parser.add_argument("csv", help="Path to the exported CSV")
    import_parser.add_argument(
        "--batch",
        default=None,
        help="Batch id recorded on new rows (default: import-<today>)",
    )
    import_parser.add_argument(
        "--dry-run", action="store_true", help="Report counts without writing"
    )
    import_parser.set_defaults(func=cmd_import_csv)

    generate_parser = subparsers.add_parser(
        "generate", help="Generate missing drafts for every idea/platform"
    )
    generate_parser.add_argument(
        "--dry-run", action="store_true", help="Report counts without writing"
    )
    generate_parser.set_defaults(func=cmd_generate_drafts)

    backup_parser = subparsers.add_parser(
        "backup", help="Create, list or restore verified database backups"
    )
    backup_parser.add_argument(
        "action", nargs="?", default="list", choices=("list", "create", "restore")
    )
    backup_parser.add_argument("path", nargs="?", help="backup file to restore")
    backup_parser.set_defaults(func=cmd_backup)

    settings_parser = subparsers.add_parser(
        "settings", help="List, get, set or reset operator settings"
    )
    settings_parser.add_argument(
        "action", nargs="?", default="list", choices=("list", "get", "set", "reset")
    )
    settings_parser.add_argument("key", nargs="?")
    settings_parser.add_argument("value", nargs="?")
    settings_parser.set_defaults(func=cmd_settings)

    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    load_settings()
    configure_logging()
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        sys.exit(1)

    args.func(args)


if __name__ == "__main__":
    main()
