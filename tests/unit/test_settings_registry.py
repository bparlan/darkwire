"""P0.2: one registry decides every operator setting.

Precedence: saved (database) > environment > code default, and
``AUTONOMEDIA_SAFE_MODE`` forces publishing off over all of them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from autonomedia.core.config import PLATFORMS, registry, settings
from autonomedia.core.database import get_pool, init_db, set_runtime_flag

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for spec in registry.REGISTRY:
        if spec.env:
            monkeypatch.delenv(spec.env, raising=False)
    init_db()


def test_every_setting_is_readable_from_the_settings_object():
    for spec in registry.REGISTRY:
        value, source = registry.resolve(spec.key)
        assert source == "default", spec.key
        assert getattr(settings, spec.key) == value, spec.key


def test_registry_keys_are_unique_and_grouped():
    keys = [spec.key for spec in registry.REGISTRY]
    assert len(keys) == len(set(keys))
    assert {spec.group for spec in registry.REGISTRY} <= set(registry.GROUPS)


def test_environment_overrides_the_default(monkeypatch):
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "45")
    assert registry.resolve("sched_min_gap_minutes") == (45.0, "env")
    assert settings.sched_min_gap_minutes == 45.0


@pytest.mark.parametrize(
    ("env", "raw", "expected"),
    [
        ("SCHED_MIN_GAP_MINUTES", "soon", 90.0),  # unparsable -> default
        ("SCHED_TICK_SECONDS", "0", 1.0),  # below minimum -> clamped
        ("SCHEDULER_MODE", "publish", "off"),  # unknown choice -> default
    ],
)
def test_bad_environment_values_never_crash(monkeypatch, env, raw, expected):
    monkeypatch.setenv(env, raw)
    key = next(spec.key for spec in registry.REGISTRY if spec.env == env)
    assert registry.get(key) == expected


def test_saved_value_beats_the_environment_and_reset_restores_it(monkeypatch):
    monkeypatch.setenv("SCHED_MIN_GAP_MINUTES", "45")
    registry.save({"sched_min_gap_minutes": 30})
    assert registry.resolve("sched_min_gap_minutes") == (30.0, "db")
    assert settings.sched_min_gap_minutes == 30.0

    registry.reset("sched_min_gap_minutes")
    assert registry.resolve("sched_min_gap_minutes") == (45.0, "env")


def test_safe_mode_forces_publishing_off_and_locks_it(monkeypatch):
    registry.save({"publish_enabled": True})
    monkeypatch.setenv("AUTONOMEDIA_SAFE_MODE", "1")

    assert registry.resolve("publish_enabled") == (False, "safe_mode")
    assert settings.publish_enabled is False
    with pytest.raises(registry.SettingsError) as error:
        registry.save({"publish_enabled": True})
    assert "publish_enabled" in error.value.errors


@pytest.mark.parametrize("zone", ["Europe/Istanbul", "UTC", "America/New_York"])
def test_timezone_accepts_iana_names(zone):
    registry.save({"timezone": zone})
    assert settings.timezone == zone


@pytest.mark.parametrize("zone", ["UTC+2", "Mars/Base", "", 2])
def test_timezone_rejects_anything_else(zone):
    with pytest.raises(registry.SettingsError) as error:
        registry.save({"timezone": zone})
    assert set(error.value.errors) == {"timezone"}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("sched_tick_seconds", 0),
        ("brand_stale_days", -1),
        ("brand_stale_days", 1.5),
        ("publish_enabled", "maybe"),
        ("scheduler_mode", "publish"),
        ("publishable_platforms", ["mastodon", "myspace"]),
        ("sched_platform_caps", {"myspace": 2}),
        ("sched_platform_caps", {"x": -1}),
        ("sched_link_window_scope", "planet"),
        ("no_such_setting", 1),
    ],
)
def test_invalid_values_are_refused_with_a_reason(key, value):
    with pytest.raises(registry.SettingsError) as error:
        registry.save({key: value})
    assert error.value.errors[key]


def test_save_is_all_or_nothing():
    with pytest.raises(registry.SettingsError):
        registry.save({"sched_min_gap_minutes": 30, "timezone": "UTC+2"})
    assert registry.resolve("sched_min_gap_minutes")[1] == "default"


def test_platform_lists_accept_lists_or_comma_text_and_store_sorted():
    registry.save({"publishable_platforms": "x, Mastodon"})
    assert settings.publishable_platforms == frozenset({"mastodon", "x"})
    assert registry.resolve("publishable_platforms")[0] == frozenset({"mastodon", "x"})


def test_platform_caps_merge_partial_input_with_defaults():
    registry.save({"sched_platform_caps": {"linkedin": 2}})
    caps = settings.sched_platform_caps
    assert caps["linkedin"] == 2
    assert caps["mastodon"] == 4
    assert set(caps) == set(PLATFORMS)


def test_string_forms_from_the_cli_are_coerced():
    registry.save({"publish_enabled": "yes", "sched_soft_pool": "12"})
    assert settings.publish_enabled is True
    assert settings.sched_soft_pool == 12


def test_the_old_scheduler_mode_flag_moves_into_settings():
    # A pre-versioning database: the flag is set and user_version is 0.
    set_runtime_flag("scheduler_mode", "dry")
    get_pool().execute("PRAGMA user_version = 0")
    get_pool().commit()
    init_db()
    assert registry.resolve("scheduler_mode") == ("dry", "db")


def test_env_example_documents_every_environment_name():
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    documented = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", text, flags=re.M))
    missing = {spec.env for spec in registry.REGISTRY if spec.env} - documented
    assert not missing


def test_cli_lists_sets_and_resets(capsys, monkeypatch):
    from autonomedia.cli import main as cli

    # main() loads .env; the operator's file must not leak into the suite.
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    main = cli.main

    main(["settings", "set", "sched_platform_caps", '{"linkedin": 2}'])
    assert settings.sched_platform_caps["linkedin"] == 2
    assert "sched_platform_caps" in capsys.readouterr().out

    main(["settings", "reset", "sched_platform_caps"])
    assert registry.resolve("sched_platform_caps")[1] == "default"

    with pytest.raises(SystemExit) as stop:
        main(["settings", "set", "timezone", "UTC+2"])
    assert stop.value.code == 2
    assert "IANA" in capsys.readouterr().err


def test_events_are_kept_at_least_as_long_as_delegation_checks():
    """Audit v3.0 D6: retention must not archive halts the offer reads."""
    with pytest.raises(registry.SettingsError) as short:
        registry.save({"events_days": 30, "confidence_delegated_days": 60})
    assert set(short.value.errors) == {"events_days", "confidence_delegated_days"}

    registry.save({"confidence_delegated_days": 60})
    with pytest.raises(registry.SettingsError) as alone:
        registry.save({"events_days": 45})
    assert set(alone.value.errors) == {"events_days"}

    registry.save({"events_days": 60})
    assert registry.get("events_days") == 60


def test_a_new_copy_has_no_platform_on_and_old_ones_keep_mastodon(monkeypatch):
    monkeypatch.setenv("PUBLISH_PLATFORMS", "none")
    assert registry.get("publishable_platforms") == frozenset()
    registry.switch_platform("bluesky", True)  # "none" is no name to be saved
    assert registry.get("publishable_platforms") == frozenset({"bluesky"})
    registry.reset("publishable_platforms")
    for left_out in ("", None):
        if left_out is None:
            monkeypatch.delenv("PUBLISH_PLATFORMS")
        else:
            monkeypatch.setenv("PUBLISH_PLATFORMS", left_out)
        assert registry.get("publishable_platforms") == frozenset({"mastodon"})
