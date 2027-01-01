"""The one read the scheduler's view is built from."""

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from autonomedia.core.config import settings
from autonomedia.core.database.connection import _db_lock, get_pool
from autonomedia.core.status import (
    NEEDS_REVIEW,
)

#: Recent publishes: the link window, the gaps, and the last week's share (M47).
RECENT_HOURS = 9 * 24.0


#: What the scheduler decides by. Times of checks and counters are left out:
#: they change every minute and move no post.
_DECIDES = (
    "SELECT id, idea_id, approved_at, paused_at, rejected_at, pinned_at, veto_until, "
    "media_id, media_alt, replaces FROM contents "
    "WHERE approved_at IS NOT NULL OR replaces IS NOT NULL ORDER BY id",
    "SELECT id, kind, type, platforms, link_url, cooldown_hours, lifetime_days, "
    "max_gap_days, campaign_id, right_away, paused_at, archived_at "
    "FROM ideas ORDER BY id",
    "SELECT COUNT(*), MAX(id), SUM(status = 'published') FROM post_history",
    "SELECT platform, status, paused_at FROM connections ORDER BY platform",
    "SELECT key, value FROM settings ORDER BY key",
    "SELECT name, value FROM runtime_flags "
    "WHERE name = 'halt' OR name LIKE 'halt:%' OR name LIKE 'first_post:%' "
    "ORDER BY name",
)


def schedule_fingerprint() -> str:
    """Equal as long as nothing changed that could move a planned post."""
    digest = hashlib.sha256()
    with _db_lock:
        conn = get_pool()
        for query in _DECIDES:
            for row in conn.execute(query):
                digest.update(repr(tuple(row)).encode())
    return digest.hexdigest()


def schedule_snapshot(now: datetime | None = None) -> dict[str, Any]:
    """Return one consistent read of the pacing inputs.

    Approved contents carry their two pause scopes, their own published count
    (a published variant is spent) and their idea × platform published count
    and last publish (repeat pacing); recent publishes (9 days) carry the idea
    link for the link window and the timestamps for the platform/global gaps.
    The clock is
    injected so schedule decisions are testable.
    """
    # The two MAX(last_posted_at) lookups name their index: left to itself the
    # planner picks ix_post_history_pacing(status, ...) and scans every
    # published row once per approved draft (O(drafts x publishes)).
    current = now or datetime.now(UTC)
    horizon_hours = max(RECENT_HOURS, settings.sched_link_window_hours)
    cutoff = (current - timedelta(hours=horizon_hours)).isoformat()
    with _db_lock:
        conn = get_pool()
        contents = [
            dict(row)
            for row in conn.execute(
                """
                SELECT c.id, c.idea_id, c.platform, c.spec_id, c.body,
                       c.approved_at, c.paused_at, c.veto_until,
                       c.media_id, c.media_alt, c.pinned_at,
                       i.topic AS idea_topic,
                       i.link_url, i.cooldown_hours, i.lifetime_days,
                       i.kind AS idea_kind, i.max_gap_days, i.campaign_id,
                       i.right_away,
                       i.paused_at AS idea_paused_at,
                       EXISTS (SELECT 1 FROM site_posts s
                        WHERE s.url = i.link_url AND s.gone_at IS NOT NULL)
                           AS link_gone,
                       conn.paused_at AS platform_paused_at,
                       fp.first_published_at AS idea_first_published_at,
                       (SELECT COUNT(*) FROM post_history p
                        WHERE p.content_id = c.id AND p.status = 'published')
                           AS published_count,
                       (SELECT MAX(p.last_posted_at)
                        FROM post_history p INDEXED BY ix_post_history_content
                        WHERE p.content_id = c.id AND p.status = 'published')
                           AS last_published_at,
                       (SELECT p.published_url FROM post_history p
                        WHERE p.content_id = c.id AND p.status = 'published'
                        ORDER BY p.id DESC LIMIT 1) AS last_published_url,
                       (SELECT p.status FROM post_history p
                        WHERE p.content_id = c.id ORDER BY p.id DESC LIMIT 1)
                           AS last_attempt_status,
                       (SELECT COUNT(*) FROM post_history p
                        WHERE p.idea_id = c.idea_id AND p.platform = c.platform
                          AND p.status = 'published') AS pair_published_count,
                       (SELECT MAX(p.last_posted_at)
                        FROM post_history p INDEXED BY ix_post_history_pair
                        WHERE p.idea_id = c.idea_id AND p.platform = c.platform
                          AND p.status = 'published') AS pair_last_published_at,
                       (SELECT MAX(p.last_posted_at)
                        FROM post_history p INDEXED BY ix_post_history_pair
                        JOIN contents o ON o.id = p.content_id
                        WHERE p.idea_id = c.idea_id AND p.platform = c.platform
                          AND p.status = 'published' AND o.id != c.id
                          AND same_words_key(o.body) = same_words_key(c.body))
                           AS same_text_posted_at,
                       -- M38: the idea's campaign (itself, when it has none).
                       (SELECT COUNT(*) FROM ideas j
                        WHERE (j.id = i.id OR j.campaign_id = i.campaign_id)
                          AND j.kind = 'recurring' AND j.paused_at IS NULL
                          AND j.archived_at IS NULL AND EXISTS (
                              SELECT 1 FROM json_each(j.platforms) t
                              WHERE t.value = c.platform)) AS campaign_texts,
                       json_array_length(i.platforms) AS campaign_platforms,
                       (SELECT MAX(p.last_posted_at) FROM ideas j
                        JOIN post_history p ON p.idea_id = j.id
                        WHERE j.campaign_id = i.campaign_id AND j.id != i.id
                          AND p.platform = c.platform
                          AND p.status = 'published') AS turn_posted_at,
                       (SELECT MAX(p.last_posted_at) FROM ideas j
                        JOIN post_history p ON p.idea_id = j.id
                        WHERE (j.id = i.id OR j.campaign_id = i.campaign_id)
                          AND p.platform != c.platform
                          AND p.status = 'published') AS spread_posted_at
                FROM contents c
                JOIN ideas i ON i.id = c.idea_id
                LEFT JOIN connections conn ON conn.platform = c.platform
                LEFT JOIN (
                    SELECT idea_id, MIN(last_posted_at) AS first_published_at
                    FROM post_history
                    WHERE status = 'published' AND last_posted_at IS NOT NULL
                    GROUP BY idea_id
                ) fp ON fp.idea_id = c.idea_id
                WHERE c.approved_at IS NOT NULL
                  AND i.archived_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM contents x WHERE x.replaces = c.id)
                  AND c.rejected_at IS NULL
                  AND EXISTS (
                      SELECT 1 FROM json_each(i.platforms) AS t
                      WHERE t.value = c.platform
                  )
                ORDER BY c.platform, c.idea_id, c.spec_id
                """
            ).fetchall()
        ]
        publishes = [
            dict(row)
            for row in conn.execute(
                """
                SELECT p.id, p.content_id, p.idea_id, p.platform,
                       p.last_posted_at, p.published_url, i.link_url,
                       i.kind AS idea_kind
                FROM post_history p
                LEFT JOIN ideas i ON i.id = p.idea_id
                WHERE p.status = 'published'
                  AND p.last_posted_at IS NOT NULL
                  AND julianday(p.last_posted_at) >= julianday(?)
                ORDER BY p.last_posted_at DESC
                """,
                (cutoff,),
            ).fetchall()
        ]
        review_count = conn.execute(
            "SELECT COUNT(*) FROM ideas WHERE status = ?", (NEEDS_REVIEW,)
        ).fetchone()[0]
    return {
        "now": current.isoformat(),
        "contents": contents,
        "publishes": publishes,
        "counts": {"review": int(review_count), "approved": len(contents)},
    }
