"""An idea's target platforms, decoded once from its JSON ``platforms`` column.

The column holds a JSON list of platform names. Readers outside the database
layer (reserve, stats, the preview and ideas routes) decode it here, so a
missing, malformed or non-list value means "no targets" everywhere alike.
"""

from __future__ import annotations

import json
from typing import Any


def idea_targets(raw: Any) -> list[str]:
    """Return the platform names in ``raw``, in stored order.

    Args:
        raw: the column value: JSON text, an already decoded list, or ``None``.

    Returns:
        Each entry as a string; ``[]`` for an empty, malformed or non-list
        value.

    Example:
        >>> idea_targets('["mastodon", "bluesky"]')
        ['mastodon', 'bluesky']
    """
    if isinstance(raw, list):
        values: Any = raw
    else:
        try:
            values = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
    if not isinstance(values, list):
        return []
    return [str(value) for value in values]


__all__ = ["idea_targets"]
