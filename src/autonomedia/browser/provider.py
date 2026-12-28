"""Launch a persistent Chromium context per platform profile, one at a time.

On failure the context manager saves a screenshot under ``storage/screenshots``
when a task id is set, then closes the browser within a bounded timeout.
"""

import asyncio
import logging
import weakref
from pathlib import Path
from types import TracebackType
from typing import Any

from playwright.async_api import BrowserContext, Playwright, async_playwright

from autonomedia.browser.session import fingerprint
from autonomedia.core.config import PROJECT_ROOT

FAILURE_DIR = PROJECT_ROOT / "storage" / "screenshots"

logger = logging.getLogger("browser_provider")

# A browser that stopped responding must not keep an operator request pending
# forever. The deadline is stricter than the connect polling window so cleanup
# reports a result instead of leaking an orphaned process silently.
CLOSE_TIMEOUT_SECONDS = 10.0

# One browser per profile at a time inside this process: a background session
# check must wait for a publish on the same profile instead of failing on
# Chromium's profile lock. Held per event loop, since a lock belongs to one;
# a loop's locks go when the loop does (audit C7: keyed by ``id(loop)`` the
# map only grew, and a new loop could reuse a dead one's id and its lock).
_profile_locks: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
] = weakref.WeakKeyDictionary()


def profile_lock(browser_data_dir: str | Path) -> asyncio.Lock:
    """The lock that serialises browsers on one profile in the running loop."""
    locks = _profile_locks.setdefault(asyncio.get_running_loop(), {})
    key = str(Path(browser_data_dir).resolve())
    lock = locks.get(key)
    if lock is None:
        lock = locks[key] = asyncio.Lock()
    return lock


class BrowserMissing(RuntimeError):
    """No browser is installed on this machine."""


class BrowserProvider:
    """Launch one persistent browser context for a platform profile.

    Every launch presents the host fingerprint: the user agent of the Chromium
    Playwright runs, a fixed viewport, and the full Chromium (``channel=
    "chromium"``) whether headed or headless, so the client hints never carry a
    ``HeadlessChrome`` brand. A profile looks like one browser at connect,
    compose, check and publish alike (F11). Only timing jitter stays random.
    """

    def __init__(
        self,
        browser_data_dir: str,
        task_id: str | None = None,
        user_agent: str | None = None,
        viewport: dict[str, int] | None = None,
        headless: bool | None = None,
        *,
        lock_held: bool = False,
    ):
        self.browser_data_dir = browser_data_dir
        # The caller already holds this profile's ``profile_lock`` (a publish
        # takes it before its claim, audit A6) and releases it itself.
        self.lock_held = lock_held
        self.task_id = task_id
        self.user_agent = user_agent
        self.viewport = viewport
        # None means the operator's default: a visible window, so the click can
        # be watched. The publish E2E server runs headless.
        self.headless = headless
        self.context: BrowserContext | None = None
        self.playwright: Playwright | None = None
        self._lock: asyncio.Lock | None = None

    def _descriptor(self) -> dict[str, Any]:
        """Resolve the fingerprint: explicit args, else the host's current one.

        The value a profile stored in ``session.json`` at connect time is not
        reused: it froze the Chrome version of that day, and the engine that
        actually runs (and reports itself in the client hints) moves on.
        """
        defaults = fingerprint()
        return {
            "user_agent": self.user_agent or defaults["user_agent"],
            "viewport": self.viewport or defaults["viewport"],
        }

    async def __aenter__(self) -> BrowserContext:
        if not self.lock_held:
            self._lock = profile_lock(self.browser_data_dir)
            await self._lock.acquire()
        try:
            return await self._open()
        except BaseException:
            self._release()
            raise

    def _release(self) -> None:
        if self._lock is not None and self._lock.locked():
            self._lock.release()
        self._lock = None

    async def _open(self) -> BrowserContext:
        self.playwright = playwright = await async_playwright().start()
        descriptor = self._descriptor()
        logger.info(
            f"Launching browser with viewport {descriptor['viewport']} and user agent "
            f"{descriptor['user_agent']}"
        )

        try:
            self.context = await playwright.chromium.launch_persistent_context(
                user_data_dir=self.browser_data_dir,
                # The full Chromium in both modes; the default headless shell
                # announces "HeadlessChrome" in Sec-CH-UA.
                channel="chromium",
                headless=self.headless if self.headless is not None else False,
                viewport=descriptor["viewport"],
                user_agent=descriptor["user_agent"],
                args=[
                    "--disable-blink-features=AutomationControlled",
                ],
            )
        except Exception as exc:
            await self._stop_playwright()
            if "Executable doesn't exist" in str(exc):
                raise BrowserMissing(
                    "no browser is installed here: let this platform post through "
                    "its API, or use the browser on another machine"
                ) from None
            raise
        return self.context

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if exc_type:
            try:
                await asyncio.wait_for(
                    self._capture_failure(exc_val), timeout=CLOSE_TIMEOUT_SECONDS
                )
            except TimeoutError:
                logger.warning(
                    "Browser failure capture timed out after %.0fs",
                    CLOSE_TIMEOUT_SECONDS,
                )
            except Exception:
                logger.exception("Failed to capture browser failure artifacts")

        if self.context is not None:
            try:
                await asyncio.wait_for(
                    self.context.close(), timeout=CLOSE_TIMEOUT_SECONDS
                )
            except TimeoutError:
                logger.warning(
                    "Browser context close timed out after %.0fs; "
                    "leaving the process to the OS",
                    CLOSE_TIMEOUT_SECONDS,
                )
            except Exception:
                logger.exception("Failed to close browser context")

        try:
            await self._stop_playwright()
        finally:
            self._release()

    async def _stop_playwright(self) -> None:
        if self.playwright is None:
            return
        try:
            await asyncio.wait_for(
                self.playwright.stop(), timeout=CLOSE_TIMEOUT_SECONDS
            )
        except TimeoutError:
            logger.warning(
                "Playwright stop timed out after %.0fs; leaving the process to the OS",
                CLOSE_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.exception("Failed to stop Playwright")

    async def _capture_failure(self, exception: BaseException | None) -> None:
        """Captures screenshots and logs on failure."""
        if self.task_id and self.context and self.context.pages:
            FAILURE_DIR.mkdir(parents=True, exist_ok=True)
            screenshot_path = str(FAILURE_DIR / f"{self.task_id}_failure.png")
            await self.context.pages[0].screenshot(path=screenshot_path)
            logger.error(
                f"Captured failure artifacts for {self.task_id} at {screenshot_path}"
            )
        else:
            logger.error(f"Failed to capture artifacts: {exception}")
