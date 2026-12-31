"""What is left until the first post goes out by itself (``setup.next``).

One ordered list for a new operator or the agent helping them: only the platforms
they chose, each step with the page and the button that settles it. It reads what
is there and changes nothing; every switch in it is the operator's own click.
"""

from __future__ import annotations

from typing import Any

from autonomedia.core.config import CONNECTABLE_PLATFORMS, PLATFORM_META, registry

PLATFORMS_PAGE = "Setup → Platforms"
SETTINGS_PAGE = "Setup → Settings"
DRAFTS_PAGE = "Library → All drafts"
TODAY_PAGE = "Today"
#: ``api_name`` of X, LinkedIn and Facebook Pages. *Connect* on their cards signs in
#: through a browser, which X forbids: a new operator is sent to Buffer instead.
BUFFER = "Buffer"
OPERATOR, AGENT = "operator", "agent"


def _step(
    key: str,
    title: str,
    done: bool,
    page: str,
    button: str,
    *,
    platform: str | None = None,
    who: str = OPERATOR,
    detail: str = "",
) -> dict[str, Any]:
    return {
        "key": key,
        "platform": platform,
        "title": title,
        "done": done,
        "page": page,
        "button": button,
        "who": who,
        "detail": detail,
    }


def _chosen(rows: dict[str, dict[str, Any]]) -> list[str]:
    """The platforms in use: connected in one way or the other."""
    return [
        name
        for name in CONNECTABLE_PLATFORMS
        if rows[name]["connected"]
        or (rows[name]["api_ready"] and rows[name]["methods"])
    ]


def _account_steps(
    name: str, row: dict[str, Any], first: dict[str, Any]
) -> list[dict[str, Any]]:
    """One step until the account is connected; then only what is still missing.

    *Post here* does the rest with one click, so nobody needs to read it out before.
    """
    label = PLATFORM_META[name].label
    by_api = bool(row["api_ready"])
    connected = bool(row["connected"]) or by_api
    way = registry.platform_settings(name)["api_name"] or ""
    if way == BUFFER and not connected:
        return [
            _step(
                "connected",
                f"Connect {label} through Buffer",
                False,
                "publish.buffer.com, then the file .env",
                f"connect {label} in Buffer, copy a key under Settings → API, write it "
                "as BUFFER_API_KEY in .env, then restart ownwire",
                platform=name,
                detail="Connect on its card would sign in through a browser instead"
                + (", which X forbids" if name == "x" else ""),
            )
        ]
    connect = _step(
        "connected",
        f"Connect {label}",
        connected,
        PLATFORMS_PAGE,
        "Connect, sign in, then Post here" if row["methods"] else "Connect",
        platform=name,
        detail="" if connected else str(row["missing"] or ""),
    )
    if not connected:
        return [connect]
    choice = f"Posts through → {way[:1].upper()}{way[1:]}"
    rest = [
        _step(
            "through",
            f"Let {label} post through the connection",
            not (by_api and way) or row["transport"] == "api",
            PLATFORMS_PAGE,
            choice if way == BUFFER else f"Post here, or: {choice}",
            platform=name,
        ),
        _step(
            "on",
            f"Turn {label} on",
            name in registry.get("publishable_platforms"),
            PLATFORMS_PAGE,
            f"the switch on the {label} card",
            platform=name,
        ),
        _step(
            "checked",
            f"Check {label}",
            bool(first["checked"]["done"]),
            PLATFORMS_PAGE,
            f"Check (on the {label} card)",
            platform=name,
        ),
    ]
    return [connect, *(step for step in rest if not step["done"])]


def _post_steps(
    name: str, first: dict[str, Any], drafted: bool
) -> list[dict[str, Any]]:
    label = PLATFORM_META[name].label
    return [
        _step(
            "drafted",
            f"Write a text for {label}",
            drafted or bool(first["approved"]["done"]),
            "any",
            "New idea",
            platform=name,
            who=AGENT,
            detail="an agent may do this: ideas.create, then drafts.generate",
        ),
        _step(
            "approved",
            f"Approve a text for {label}",
            bool(first["approved"]["done"] or first["published"]["done"]),
            "Today → Review",
            "Approve",
            platform=name,
        ),
        _step(
            "published",
            f"Publish the first post on {label}",
            bool(first["published"]["done"]),
            DRAFTS_PAGE,
            "Publish now",
            platform=name,
        ),
        _step(
            "confirmed",
            f"Look at that post, then confirm {label}",
            bool(first["confirmed"]["done"]),
            PLATFORMS_PAGE,
            "Confirm first post",
            platform=name,
        ),
    ]


def steps(platforms: list[str] | None = None) -> dict[str, Any]:
    """Every step until the first post goes out by itself, in order.

    Args:
        platforms: the platforms the operator chose; ``None`` takes those connected.

    Returns:
        ``platforms``, ``steps`` (``key``, ``platform``, ``title``, ``done``, ``page``,
        ``button``, ``who``, ``detail``), ``next`` (the first step not done, or
        ``None``) and ``left`` (how many are not done).
    """
    from autonomedia.connect import flows
    from autonomedia.core import first_post
    from autonomedia.core.database import live_draft_platforms

    rows = {row["platform"]: row for row in flows.status()}
    names = platforms if platforms is not None else _chosen(rows)
    zone, zone_source = registry.resolve("timezone")
    mode = registry.get("scheduler_mode")
    checklists = {
        name: {step["key"]: step for step in first_post.checklist(name)["steps"]}
        for name in names
    }
    drafted = live_draft_platforms()

    found = [
        _step(
            "timezone",
            "Set the timezone",
            zone_source != "default",
            TODAY_PAGE,
            "Use … (your timezone)",
            detail=f"now {zone}",
        )
    ]
    if not names:
        found.append(
            _step(
                "connected",
                "Connect a platform",
                False,
                PLATFORMS_PAGE,
                "Connect (on its card)",
                detail="name the chosen ones with platforms to see their steps",
            )
        )
    for name in names:
        found += _account_steps(name, rows[name], checklists[name])
    found.append(
        _step(
            "publishing",
            "Allow publishing",
            bool(registry.get("publish_enabled")),
            SETTINGS_PAGE,
            "Publishing enabled, then Save",
            detail="safe mode is on: AUTONOMEDIA_SAFE_MODE in .env"
            if registry.safe_mode()
            else "",
        )
    )
    for name in names:
        found += _post_steps(name, checklists[name], name in drafted)
    found.append(
        _step(
            "mode",
            "Let approved texts go out by themselves",
            mode == "live",
            TODAY_PAGE,
            "Live",
            detail={"off": "now Off", "dry": "now Rehearsal"}.get(mode, ""),
        )
    )
    left = [step for step in found if not step["done"]]
    return {
        "platforms": names,
        "steps": found,
        "next": left[0] if left else None,
        "left": len(left),
    }


__all__ = ["steps"]
