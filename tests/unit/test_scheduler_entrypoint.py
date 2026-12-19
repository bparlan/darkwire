"""Contract tests for the scheduler module entrypoint (INC-21)."""

from autonomedia import scheduler
from autonomedia.scheduler import __main__ as scheduler_entry


def test_main_configures_logging_then_awaits_the_loop(monkeypatch):
    calls: list[str] = []

    async def fake_loop(**_kwargs) -> None:
        calls.append("loop")

    monkeypatch.setattr(scheduler.loop, "run_scheduler", fake_loop)
    monkeypatch.setattr(
        scheduler_entry, "load_settings", lambda: calls.append("settings")
    )
    monkeypatch.setattr(
        scheduler_entry, "configure_logging", lambda *a, **k: calls.append("logging")
    )

    scheduler_entry.main()

    assert calls == ["settings", "logging", "loop"]


def test_run_scheduler_is_a_coroutine_loop():
    assert scheduler.run_scheduler.__doc__ is not None
    result = scheduler.run_scheduler()
    result.close()  # never awaited: the loop only ends on cancellation
