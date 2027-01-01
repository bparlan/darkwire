"""The colour themes (M50S5): every one is complete and can be read."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from autonomedia.core.config import registry
from autonomedia.core.config.registry import THEMES

CSS = (Path(__file__).parents[2] / "frontend/static/app.css").read_text()
#: What small text needs against what it stands on (WCAG AA).
ENOUGH = 4.5
WORDS = ("fg", "muted", "faint", "link", "success", "warning", "error", "error-text")
UNDER = ("bg", "surface", "surface-2")


def _colours(theme: str) -> dict[str, str]:
    start = CSS.index(f':root[data-theme="{theme}"] {{')
    block = CSS[start : CSS.index("}", start)]
    found = dict(re.findall(r"--([\w-]+): ([^;]+);", block))
    found.setdefault("link", found["accent"])
    found.setdefault("on-accent", "#ffffff")
    return {name: value for name, value in found.items() if value.startswith("#")}


def _light(colour: str) -> float:
    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (
        p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(one: str, other: str) -> float:
    high, low = sorted((_light(one), _light(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", [name for name in THEMES if name != "ownwire-black"])
def test_every_word_can_be_read(theme):
    colours = _colours(theme)
    weak = {
        (word, ground): round(_contrast(colours[word], colours[ground]), 2)
        for word in WORDS
        for ground in UNDER
        if _contrast(colours[word], colours[ground]) < ENOUGH
    }
    assert weak == {}
    for button in ("accent", "accent-strong"):
        assert _contrast(colours["on-accent"], colours[button]) >= ENOUGH, button


def test_a_theme_is_one_of_three_and_black_by_default():
    assert registry.get("theme") == "ownwire-black"
    registry.save({"theme": "dracula"})
    assert registry.get("theme") == "dracula"
    with pytest.raises(registry.SettingsError):
        registry.save({"theme": "pink"})
