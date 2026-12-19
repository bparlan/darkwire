"""Scheduler mode (off / dry / live) and the global halt switch."""

from autonomedia.core.config import registry, settings
from autonomedia.core.database import (
    clear_halt,
    halt_platform,
    set_runtime_flag,
)

SCHEDULER_MODES = ("off", "dry", "live")


def effective_mode() -> str:
    """The saved operator mode, otherwise the environment or default."""
    return settings.scheduler_mode


def set_mode(mode: str) -> str:
    """Persist an operator mode so the running loop picks it up next tick."""
    if mode not in SCHEDULER_MODES:
        raise ValueError(f"Unknown scheduler mode: {mode}")
    registry.save({"scheduler_mode": mode})
    return mode


def halt_scheduler(reason: str | None = None, platform: str | None = None) -> str:
    """Halt everything, or one ``platform``, with an operator-readable reason."""
    text = (reason or "").strip() or "operator halted from the rail"
    if platform is None:
        set_runtime_flag("halt", text)
    else:
        halt_platform(platform, text)
    return text


def reset_halt(platform: str | None = None) -> None:
    """Clear one platform's halt, or the global one; for the API and CLI."""
    clear_halt(platform)
