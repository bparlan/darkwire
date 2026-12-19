"""A11: the shared small helpers behave as the copies they replaced."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from autonomedia.core import backup, retention
from autonomedia.core.targets import idea_targets
from autonomedia.core.timeutil import DAILY_AFTER, daily_due, in_rolling_day

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def test_idea_targets_reads_every_stored_shape():
    assert idea_targets('["mastodon", "bluesky"]') == ["mastodon", "bluesky"]
    assert idea_targets(["x", 1]) == ["x", "1"]
    for empty in (None, "", "[]", "not json", '{"a": 1}', '"mastodon"'):
        assert idea_targets(empty) == []


def test_the_rolling_day_is_the_last_24_hours():
    assert in_rolling_day((NOW - timedelta(hours=23, minutes=59)).isoformat(), NOW)
    assert in_rolling_day("2026-12-18 12:00:00", NOW)  # exactly 24 h, naive UTC
    assert not in_rolling_day((NOW - timedelta(hours=24, seconds=1)).isoformat(), NOW)
    assert not in_rolling_day(None, NOW)
    assert not in_rolling_day("garbage", NOW)


def test_backup_and_retention_share_one_daily_rule():
    for due in (backup.backup_due, retention.due, daily_due):
        assert due(None, NOW)
        assert due(NOW - DAILY_AFTER, NOW)
        assert not due(NOW - DAILY_AFTER + timedelta(seconds=1), NOW)
