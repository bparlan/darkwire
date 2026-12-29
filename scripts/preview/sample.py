"""Made-up content to look at: ideas, drafts, notes, an article and old posts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from autonomedia.articles.fields import clean
from autonomedia.core.config import registry
from autonomedia.core.database import (
    Message,
    add_note,
    approve_content,
    create_article,
    get_pool,
    keep_message,
    record_post,
    save_content,
    store_idea,
)
from autonomedia.core.idea_kind import RECURRING
from autonomedia.engagement.store import save_metrics
from scripts.preview.world import SITE
from tests.fake_github import REPOSITORY

PLATFORMS = (
    "mastodon",
    "bluesky",
    "threads",
    "x",
    "linkedin",
    "facebook_pages",
    "farcaster",
)
#: Topic, text, its link, approved, and on how many days it was posted before.
IDEAS = (
    (
        "Small tools",
        "A small tool that does one thing is easy to trust. I still use three I wrote "
        "ten years ago.",
        f"{SITE}/2026/11/02/small-tools",
        True,
        (3, 12, 20),
    ),
    (
        "Workshops",
        "The best question in my last workshop came in the final minute. Now I end "
        "ten minutes early on purpose.",
        None,
        True,
        (6, 17),
    ),
    (
        "Yavaş yazmak",
        "Yavaş yazdığım metinleri daha az düzeltiyorum. Acele etmek bana hiç zaman "
        "kazandırmadı.",
        f"{SITE}/2026/10/12/yavas-yazi",
        True,
        (9,),
    ),
    (
        "Open notes",
        "I publish my working notes, unfinished. People correct them, and that is the "
        "point.",
        None,
        True,
        (),
    ),
    (
        "Asking for help",
        "Asking a clear question is half of the answer. Write down what you tried "
        "first.",
        None,
        False,
        (),
    ),
    (
        "Toplantılar",
        "Gündemi olmayan toplantıya gitmiyorum. Önce bir paragraf yazın, belki "
        "toplantıya gerek kalmaz.",
        None,
        False,
        (),
    ),
)
NOTES = (
    "A client asked why the simple version costs more. Because leaving things out is "
    "the work.",
    "Kahve makinesi bozulunca ekip ilk defa birbiriyle konuştu.",
    "Try: one post that only asks a question.",
)
ARTICLE = """I keep a list of things I decided **not** to build.

## Why write it down

A no without a reason comes back every spring.

- it saves the discussion
- it shows what we were afraid of
- some of them turn into a yes
"""


def _old_posts(idea_id: str, drafts: dict[str, str], days: tuple[int, ...]) -> None:
    for number, age in enumerate(days):
        for step, platform in enumerate(PLATFORMS[: 5 - number]):
            record_post(
                idea_id,
                platform,
                True,
                url=f"https://example.com/{platform}/{idea_id[:6]}-{age}",
                content_id=drafts[platform],
            )
            posted = datetime.now(UTC) - timedelta(days=age, hours=step)
            conn = get_pool()
            row = conn.execute("SELECT MAX(id) FROM post_history").fetchone()[0]
            conn.execute(
                "UPDATE post_history SET last_posted_at = ? WHERE id = ?",
                (posted.isoformat(), row),
            )
            conn.commit()
            save_metrics(
                row,
                platform,
                {
                    "likes": (age * 7 + step * 5) % 40,
                    "reposts": (age + step) % 7,
                    "replies": (age * step) % 5,
                    "quotes": None,
                    "views": 90 + age * 31 + step * 47,
                },
            )


def fill() -> None:
    """Put the sample content into an empty database."""
    registry.save(
        {
            "publishable_platforms": list(PLATFORMS),
            "api_platforms": [p for p in PLATFORMS if p != "farcaster"],
            "posting_windows": "any",
            "scheduler_mode": "dry",
            "sched_tick_seconds": 5,
            "sched_min_gap_minutes": 0,
            "sched_global_gap_minutes": 0,
            "publish_min_interval_seconds": 0,
            "site_url": SITE,
            "site_repository": REPOSITORY,
        }
    )
    for topic, text, link, approved, days in IDEAS:
        idea_id = store_idea(
            topic, text, list(PLATFORMS), kind=RECURRING, link_url=link
        )
        body = f"{text}\n\n{link}" if link else text
        drafts = {p: save_content(idea_id, p, body)["id"] for p in PLATFORMS}
        _old_posts(idea_id, drafts, days)
        for platform in PLATFORMS if approved else ():
            fresh = save_content(
                idea_id, platform, f"{body}\n\n#preview", new_line=bool(days)
            )
            approve_content(fresh["id"])
    for text in NOTES:
        add_note(text)
    keep_message(
        Message(
            ref="sample:1",
            words="Most roadmaps are wishes with dates on them.",
            source="telegram",
            theirs=True,
            by="Ada",
        )
    )
    fields = {"title": "Things I will not build", "lang": "en", "body": ARTICLE}
    create_article(clean(fields), agents_may_read=False)


__all__ = ["PLATFORMS", "fill"]
