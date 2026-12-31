"""A text ends as it was written, on every platform."""

from __future__ import annotations

import pytest

from autonomedia.core.config.platforms import PLATFORM_META
from autonomedia.core.platform import handler_classes


@pytest.mark.parametrize("platform", sorted(PLATFORM_META))
@pytest.mark.parametrize("text", ["One. Two.", "Wait...", "Really?", "No stop"])
def test_the_last_sign_stays(platform: str, text: str, tmp_path) -> None:
    handler = handler_classes()[platform](str(tmp_path))
    assert handler.format_post(text, []) == text
    assert handler.format_post(text, ["#tag"]).startswith(text)
    assert handler.format_post(text, [], "https://example.com/a").startswith(text)
