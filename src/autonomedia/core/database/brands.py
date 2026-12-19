"""The Brand Ledger: brands, per-platform handles, hashtags."""

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.core.brand_handles import canonical_handle, split_handle
from autonomedia.core.config import CONNECTABLE_PLATFORMS, settings
from autonomedia.core.database.connection import _db_lock, get_pool


# --- Brands: one handle per platform, rendered into drafts -------------------
def _canonical_hashtag(value: str) -> str:
    """Strip a hashtag to letters, digits and underscores."""
    return "".join(char for char in value if char.isalnum() or char == "_")


def brand_hashtag(display_name: str, key: str = "") -> str:
    """Derive the baseline hashtag from a brand's display name."""
    if not display_name:
        display_name = key
    tag = _canonical_hashtag(display_name)
    if not tag:
        tag = _canonical_hashtag(key)
    return f"#{tag}" if tag else ""


def normalize_brand_hashtag(value: str | None, display_name: str, key: str = "") -> str:
    """Canonicalize an operator-supplied hashtag, deriving it when blank."""
    raw = (value or "").strip().lstrip("#")
    tag = _canonical_hashtag(raw)
    if tag:
        return f"#{tag}"
    return brand_hashtag(display_name, key)


def _brand_is_stale(checked_at: Any) -> bool:
    """True when the handle was never checked or the check has aged out."""
    if not checked_at:
        return True
    text = str(checked_at).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return True
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return datetime.now(UTC) - moment > timedelta(days=settings.brand_stale_days)


def _group_brands(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Fold one LEFT JOIN row per handle into one brand record per key."""
    brands: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = row["key"]
        brand = brands.get(key)
        if brand is None:
            brand = brands[key] = {
                "key": key,
                "display_name": row["display_name"],
                "hashtag": row["hashtag"] or brand_hashtag(row["display_name"], key),
                "checked_at": row["checked_at"],
                "archived_at": row["archived_at"],
                "stale": _brand_is_stale(row["checked_at"]),
                "handles": {},
            }
        if row["platform"]:
            brand["handles"][row["platform"]] = {
                "username": row["username"],
                "profile_url": row["profile_url"],
            }
    return list(brands.values())


def _brand_select(where: str) -> str:
    return f"""
        SELECT b.key, b.display_name, b.hashtag, b.checked_at, b.archived_at,
               h.platform, h.username, h.profile_url
        FROM brands b
        LEFT JOIN brand_handles h ON h.brand_key = b.key
        {where}
        ORDER BY b.key COLLATE NOCASE, h.platform
    """


def list_brands(include_archived: bool = False) -> list[dict[str, Any]]:
    """Return brands with their handles; archived rows are opt-in."""
    where = "" if include_archived else "WHERE b.archived_at IS NULL"
    with _db_lock:
        rows = get_pool().execute(_brand_select(where)).fetchall()
    return _group_brands(rows)


def get_brand(key: str) -> dict[str, Any] | None:
    """Return one brand by key (case-insensitive), archived or not."""
    with _db_lock:
        rows = (
            get_pool()
            .execute(_brand_select("WHERE b.key = ? COLLATE NOCASE"), (key,))
            .fetchall()
        )
    brands = _group_brands(rows)
    return brands[0] if brands else None


def create_brand(
    key: str,
    display_name: str | None = None,
    hashtag: str | None = None,
) -> dict[str, Any] | None:
    """Create a brand; ``None`` when the key already exists.

    The baseline hashtag is stored once; blank derives it from the display name.
    """
    key = key.strip()
    if not key:
        return None
    display = (display_name or key).strip() or key
    tag = normalize_brand_hashtag(hashtag, display, key)
    with _db_lock:
        conn = get_pool()
        taken = conn.execute(
            "SELECT 1 FROM brands WHERE key = ? COLLATE NOCASE", (key,)
        ).fetchone()
        if taken:
            return None
        conn.execute(
            "INSERT INTO brands (key, display_name, hashtag) VALUES (?, ?, ?)",
            (key, display, tag),
        )
        conn.commit()
    return get_brand(key)


def update_brand(
    key: str,
    display_name: str | None = None,
    hashtag: str | None = None,
) -> dict[str, Any] | None:
    """Rename a brand and/or set its baseline hashtag, keeping its key.

    Omitting a field keeps the stored value. An empty hashtag derives a new one
    from the resulting display name.
    """
    brand = get_brand(key)
    if brand is None:
        return None
    display = (
        brand["display_name"]
        if display_name is None
        else (display_name.strip() or brand["display_name"])
    )
    tag = (
        brand["hashtag"]
        if hashtag is None
        else normalize_brand_hashtag(hashtag, display, brand["key"])
    )
    with _db_lock:
        conn = get_pool()
        conn.execute(
            "UPDATE brands SET display_name = ?, hashtag = ? "
            "WHERE key = ? COLLATE NOCASE",
            (display, tag, brand["key"]),
        )
        conn.commit()
    return get_brand(key)


def set_brand_handle(
    key: str,
    platform: str,
    username: str,
    profile_url: str | None = None,
) -> dict[str, Any] | None:
    """Insert or replace one platform handle; ``None`` for an unknown brand.

    A write that omits ``profile_url`` keeps the stored one: the handle editor
    only sends usernames, and a username edit must not wipe an operator-supplied
    profile link.
    """
    brand = get_brand(key)
    if brand is None:
        return None
    normalized, derived_url = split_handle(platform, username)
    stored_url = (profile_url or "").strip() or derived_url
    with _db_lock:
        conn = get_pool()
        conn.execute(
            """
            INSERT INTO brand_handles (brand_key, platform, username, profile_url)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(brand_key, platform) DO UPDATE SET
                username = excluded.username,
                profile_url = COALESCE(excluded.profile_url, brand_handles.profile_url)
            """,
            (brand["key"], platform, normalized, stored_url),
        )
        conn.commit()
    return get_brand(key)


def add_brand_handle(
    key: str,
    platform: str,
    username: str,
    profile_url: str | None = None,
) -> bool:
    """Insert a handle only when absent; returns whether a row was written."""
    brand = get_brand(key)
    if brand is None:
        return False
    normalized, derived_url = split_handle(platform, username)
    stored_url = (profile_url or "").strip() or derived_url
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "INSERT OR IGNORE INTO brand_handles "
            "(brand_key, platform, username, profile_url) VALUES (?, ?, ?, ?)",
            (brand["key"], platform, normalized, stored_url),
        )
        conn.commit()
        return cursor.rowcount > 0


def touch_brand(key: str) -> dict[str, Any] | None:
    """Record an operator's manual handle check without scraping anything."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE brands SET checked_at = CURRENT_TIMESTAMP "
            "WHERE key = ? COLLATE NOCASE",
            (key,),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_brand(key)


def archive_brand(key: str, archived: bool = True) -> dict[str, Any] | None:
    """Archive or restore a brand; drafts keep their already-rendered text."""
    with _db_lock:
        conn = get_pool()
        cursor = conn.execute(
            "UPDATE brands SET archived_at = "
            "CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END "
            "WHERE key = ? COLLATE NOCASE",
            (1 if archived else 0, key),
        )
        conn.commit()
        if cursor.rowcount == 0:
            return None
    return get_brand(key)


def brand_index() -> dict[str, dict[str, Any]]:
    """Return ``{casefolded key: {key, display_name, handles}}``.

    One query loads every brand and handle so token resolution does not issue
    a query per token. A brand with no handles is present with an empty map,
    which lets the resolver tell "unknown key" from "no handle on this
    platform".
    """
    with _db_lock:
        rows = (
            get_pool()
            .execute(
                """
            SELECT b.key, b.display_name, b.hashtag, h.platform, h.username
            FROM brands b
            LEFT JOIN brand_handles h ON h.brand_key = b.key
            ORDER BY b.key COLLATE NOCASE, h.platform
            """
            )
            .fetchall()
        )
    index: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = index.setdefault(
            row["key"].casefold(),
            {
                "key": row["key"],
                "display_name": row["display_name"],
                "hashtag": row["hashtag"]
                or brand_hashtag(row["display_name"], row["key"]),
                "handles": {},
            },
        )
        if row["platform"]:
            entry["handles"][row["platform"]] = canonical_handle(
                row["platform"], row["username"]
            )
    return index


def brand_coverage() -> list[dict[str, Any]]:
    """Report active brands missing a handle on a connectable platform."""
    return [
        {
            "key": brand["key"],
            "missing": [
                platform
                for platform in CONNECTABLE_PLATFORMS
                if platform not in brand["handles"]
            ],
        }
        for brand in list_brands()
    ]
