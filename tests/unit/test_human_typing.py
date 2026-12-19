"""Human-speed typing: exact text, jitter band, word pauses (M18S1).

``type_like_human`` is the only place the runtime controls typing rhythm, so
these tests record its event stream instead of sleeping: every chunk must
reconstruct the draft byte-for-byte, every keystroke delay must stay inside the
documented jitter band, and pauses must fall exactly between words.
"""

import importlib
from pathlib import Path

import pytest

from autonomedia.core.platform import base as platform_base

MASTODON_MODULE = "autonomedia.platforms.mastodon.task_handler"


def _write_png(path: str) -> None:
    Path(path).write_bytes(b"png")


def _png_exists(path: str) -> bool:
    return Path(path).exists()


class RecordingLocator:
    """Locator double that records the typing stream instead of pressing keys."""

    def __init__(self) -> None:
        self.chunks: list[str] = []
        self.delays: list[float] = []

    async def press_sequentially(self, chunk: str, delay: float) -> None:
        self.chunks.append(chunk)
        self.delays.append(delay)

    async def inner_text(self) -> str:
        return "".join(self.chunks)


class RecordedRhythm:
    """Replacement for the two nondeterministic sources in the base module."""

    def __init__(self) -> None:
        self.draws: list[tuple[float, float]] = []
        self.pauses: list[float] = []

    def uniform(self, low: float, high: float) -> float:
        self.draws.append((low, high))
        return low

    async def sleep(self, delay: float) -> None:
        self.pauses.append(delay)


@pytest.fixture
def rhythm(monkeypatch):
    """Make typing instant and deterministic while recording every draw."""
    recorded = RecordedRhythm()
    monkeypatch.setattr(platform_base.random, "uniform", recorded.uniform)
    monkeypatch.setattr(platform_base.asyncio, "sleep", recorded.sleep)
    return recorded


def _handler(browser_data_dir: Path):
    handler_class = getattr(importlib.import_module(MASTODON_MODULE), "MastodonHandler")
    return handler_class(str(browser_data_dir), task_id="test")


class FakeComposer:
    def __init__(self, locator: RecordingLocator) -> None:
        self.first = locator

    async def count(self) -> int:
        return 1


class FakePage:
    """Composer page that records navigation and forbids any click path."""

    def __init__(self, locator: RecordingLocator) -> None:
        self.composer = FakeComposer(locator)
        self.screenshots: list[str] = []

    async def goto(self, url: str) -> None:
        self.url = url

    async def screenshot(self, path: str) -> None:
        self.screenshots.append(path)
        _write_png(path)

    def get_by_placeholder(self, placeholder: str) -> FakeComposer:
        return self.composer

    def locator(self, selector: str):
        raise AssertionError(f"unexpected fallback selector: {selector}")

    def get_by_role(self, *args, **kwargs):
        raise AssertionError("compose must not resolve a role control")

    def click(self, *args, **kwargs):
        raise AssertionError("compose must not click")


class FakeBrowserContext:
    def __init__(self, page: FakePage) -> None:
        self.pages = [page]

    async def new_page(self) -> FakePage:
        return self.pages[0]


@pytest.mark.parametrize(
    "text", ["hello", "draft words", "one two three", "naïve café"]
)
async def test_typed_chunks_reconstruct_the_exact_text(text, tmp_path, rhythm):
    locator = RecordingLocator()

    await _handler(tmp_path / "profile").type_like_human(locator, text)

    assert "".join(locator.chunks) == text


@pytest.mark.parametrize("text", ["draft words", "one two three", "naïve café"])
async def test_each_keystroke_delay_stays_in_the_jitter_band(text, tmp_path, rhythm):
    locator = RecordingLocator()

    await _handler(tmp_path / "profile").type_like_human(locator, text)

    assert locator.delays
    assert all(45 <= delay <= 140 for delay in locator.delays)


@pytest.mark.parametrize("text", ["draft words", "one two three", "naïve café"])
async def test_pauses_occur_only_between_words(text, tmp_path, rhythm):
    locator = RecordingLocator()

    await _handler(tmp_path / "profile").type_like_human(locator, text)

    assert len(rhythm.pauses) == len(text.split(" ")) - 1
    assert all(0.15 <= pause <= 0.6 for pause in rhythm.pauses)


@pytest.mark.parametrize("text", ["solo", "draft words here"])
async def test_random_draws_stay_inside_the_documented_bands(text, tmp_path, rhythm):
    """Jitter and pause sources may not request values outside their bands."""
    locator = RecordingLocator()

    await _handler(tmp_path / "profile").type_like_human(locator, text)

    assert rhythm.draws
    for low, high in rhythm.draws:
        assert low <= high
        assert (45 <= low and high <= 140) or (0.15 <= low and high <= 0.6)


async def test_single_word_types_once_without_pause(tmp_path, rhythm):
    locator = RecordingLocator()

    await _handler(tmp_path / "profile").type_like_human(locator, "solo")

    assert locator.chunks == ["solo"]
    assert rhythm.pauses == []


@pytest.mark.parametrize("text", ["a  b ", " leading", "two  spaces  "])
async def test_repeated_and_trailing_spaces_are_typed_verbatim(text, tmp_path, rhythm):
    locator = RecordingLocator()

    await _handler(tmp_path / "profile").type_like_human(locator, text)

    assert "".join(locator.chunks) == text


async def test_compose_types_the_stored_draft_and_captures_evidence(
    tmp_path, monkeypatch, rhythm
):
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "Cookies").write_text("session state")
    evidence_dir = tmp_path / "evidence"
    monkeypatch.setattr(platform_base, "EVIDENCE_DIR", evidence_dir)
    monkeypatch.setenv("COMPOSE_HOLD_SECONDS", "0")

    locator = RecordingLocator()
    page = FakePage(locator)
    context = FakeBrowserContext(page)

    class FakeBrowserProvider:
        def __init__(self, browser_data_dir, task_id=None):
            self.browser_data_dir = browser_data_dir
            self.task_id = task_id

        async def __aenter__(self):
            return context

        async def __aexit__(self, *exc_info):
            return False

    module = importlib.import_module(MASTODON_MODULE)
    monkeypatch.setattr(module, "BrowserProvider", FakeBrowserProvider)

    handler = _handler(profile)

    async def skip_delay(*args, **kwargs):
        return None

    monkeypatch.setattr(handler, "random_delay", skip_delay)

    result = await handler.compose("draft words", options={})

    assert "".join(locator.chunks) == "draft words"
    assert result["observed_text"] == "draft words"
    assert result["text_matches"] is True
    assert page.screenshots == [result["evidence_path"]]
    assert Path(result["evidence_path"]).parent == evidence_dir
    assert _png_exists(result["evidence_path"])
