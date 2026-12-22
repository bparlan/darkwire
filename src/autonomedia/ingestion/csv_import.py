"""Import an exported idea CSV as the local library (M20).

The exporter's CSV is a record of what the operator already published, not a
source of truth for the runtime. This module reads it once, keeps the original
row id and text, derives the fields the runtime needs (platform matrix, link,
hashtags, mentions), and inserts missing rows. A second run changes nothing.

Nothing is rewritten and nothing is published: rows land as drafts for review.
"""

import csv
import hashlib
import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from autonomedia.core.config import CONNECTABLE_PLATFORMS
from autonomedia.core.database import init_db, upsert_imported_idea
from autonomedia.core.status import NEEDS_REVIEW, PENDING_REWRITE

__all__ = ["DEFAULT_PLATFORMS", "SENSITIVE", "import_csv"]

# The platform matrix for imported ideas: the six the export was made for.
# Platforms added later (Farcaster, Nostr, Lens) are targeted per idea, never by an
# import.
DEFAULT_PLATFORMS: dict[str, tuple[str, ...]] = {
    "RefLink": ("mastodon", "x", "bluesky", "threads"),
    "SelfPromotion": tuple(
        p for p in CONNECTABLE_PLATFORMS if p not in ("farcaster", "nostr", "lens")
    ),
}

SENSITIVE = ("war", "mass killings", "dystopia", "betting")

_URL_RE = re.compile(r"https?://[^\s]+")
_HASHTAG_RE = re.compile(r"#\w+")
_MENTION_RE = re.compile(r"(?<![\w@])@\w+")
_SENSITIVE_RE = re.compile(r"\b(?:war|betting)\b|mass killings|dystopia")


def _extract(text: str) -> tuple[str | None, list[str], list[str]]:
    url = _URL_RE.search(text)
    return (
        url.group(0) if url else None,
        _HASHTAG_RE.findall(text),
        _MENTION_RE.findall(text),
    )


def _sensitive(text: str) -> bool:
    return bool(_SENSITIVE_RE.search(text.lower()))


def import_csv(
    path: str | Path,
    *,
    batch_id: str | None = None,
    dry_run: bool = False,
    platforms: dict[str, Iterable[str]] | None = None,
) -> dict[str, Any]:
    """Insert every importable row once and report what happened.

    ``platforms`` overrides the default type -> platform matrix; an unknown or
    missing type falls back to no platforms, which keeps the row reviewable
    instead of guessing.
    """
    source = Path(path)
    matrix = platforms or DEFAULT_PLATFORMS
    batch = batch_id or f"import-{date.today().isoformat()}"

    if not dry_run:
        init_db()

    report: dict[str, Any] = {
        "batch_id": batch,
        "total": 0,
        "inserted": 0,
        "existing": 0,
        "skipped": 0,
        "needs_review": 0,
        "bare_urls": 0,
    }

    with source.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            report["total"] += 1
            row_id = (row.get("id") or "").strip()
            body = (row.get("post_text") or "").strip()
            if not body:
                report["skipped"] += 1
                continue
            idea_type = (row.get("type") or "").strip()
            if not row_id:
                # The exporter left later rows without an id. Hash the exported
                # text so the same row always lands on the same local idea and
                # a second import still changes nothing.
                digest = hashlib.sha1(f"{idea_type}\0{body}".encode()).hexdigest()[:16]
                row_id = f"csv-{digest}"
            text = _URL_RE.sub("", body).strip()
            link_url, hashtags, mentions = _extract(body)
            if text:
                base_content = text
            else:
                report["bare_urls"] += 1
                base_content = ""

            topic = (row.get("topic") or "").strip()
            if not topic:
                topic = text.splitlines()[0].strip() if text else idea_type
            status = NEEDS_REVIEW if _sensitive(body) else PENDING_REWRITE
            if status == NEEDS_REVIEW:
                report["needs_review"] += 1

            if dry_run:
                continue

            inserted = upsert_imported_idea(
                row_id,
                topic[:500],
                base_content,
                list(matrix.get(idea_type, ())),
                idea_type=idea_type,
                follow=True,
                batch_id=batch,
                link_url=link_url,
                hashtags=hashtags,
                mentions=mentions,
                status=status,
            )
            if inserted:
                report["inserted"] += 1
            else:
                report["existing"] += 1

    return report
