"""What worked: the Calendar's Results page (M40S2).

Ranks published posts by the numbers the ``engagement`` job read. Reactions are
likes, reposts, replies and quotes together. A rate counts only posts whose
numbers were read: a post nobody could measure is not a post nobody liked.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from autonomedia.engagement import collect as engagement
from autonomedia.engagement import store

BEST_POSTS = 5
REACTIONS = ("likes", "reposts", "replies", "quotes")

Row = dict[str, Any]


def _measured(row: Row) -> bool:
    return row["fetched_at"] is not None


def _reactions(row: Row) -> int:
    return sum(int(row[name] or 0) for name in REACTIONS)


def _views(rows: list[Row]) -> int | None:
    """Views of all ``rows``; ``None`` when no platform among them reports any."""
    known = [int(row["views"]) for row in rows if row["views"] is not None]
    return sum(known) if known else None


def _grouped(
    rows: list[Row], key: Callable[[Row], str | None], label: Callable[[Row], Row]
) -> list[Row]:
    """Posts, reactions and views per ``key``, the best rate first."""
    groups: dict[Any, list[Row]] = {}
    for row in rows:
        name = key(row)
        if name is not None:
            groups.setdefault(name, []).append(row)
    found = []
    for members in groups.values():
        read = [row for row in members if _measured(row)]
        reactions = sum(_reactions(row) for row in read)
        found.append(
            {
                **label(members[0]),
                "posts": len(members),
                "measured": len(read),
                "reactions": reactions,
                "views": _views(read),
                "per_post": round(reactions / len(read), 1) if read else None,
            }
        )
    found.sort(key=lambda g: (-(g["per_post"] or 0), -(g["views"] or 0), -g["posts"]))
    return found


def collect(days: int) -> dict[str, Any]:
    """The best posts of the last ``days``, and how platforms and ideas did."""
    rows = store.posts_with_metrics(days)
    read = [row for row in rows if _measured(row)]
    best = sorted(
        (row for row in read if _reactions(row) or row["views"]),
        key=lambda row: (_reactions(row), int(row["views"] or 0)),
        reverse=True,
    )
    return {
        "days": days,
        "posts": len(rows),
        "measured": len(read),
        "reactions": sum(_reactions(row) for row in read),
        "views": _views(read),
        "best": [{**row, "reactions": _reactions(row)} for row in best[:BEST_POSTS]],
        "platforms": _grouped(
            rows,
            lambda row: str(row["platform"]),
            lambda row: {"platform": row["platform"]},
        ),
        "ideas": _grouped(
            rows,
            # Several ideas can share a topic; it is one row, led by the newest.
            lambda row: row["idea_topic"] and str(row["idea_topic"]).casefold(),
            lambda row: {"idea_id": row["idea_id"], "topic": row["idea_topic"]},
        ),
        "sources": engagement.status(),
    }


def with_reactions(days: int) -> list[Row]:
    """The posts of the last ``days``, each with its reactions; ``None``: unread."""
    return [
        {**row, "reactions": _reactions(row) if _measured(row) else None}
        for row in store.posts_with_metrics(days)
    ]


__all__ = ["BEST_POSTS", "collect", "with_reactions"]
