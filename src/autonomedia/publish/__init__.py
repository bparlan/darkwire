"""The single publish path: claim, attempt, one click, evidence, finalize.

Submodules: ``preflight`` (every check before a claim), ``run`` (one attempt
end to end), ``browser_flow`` (the Playwright click and proof), ``permalinks``
and ``errors``.
"""

from .errors import (
    PublishConflict,
    PublishDisabled,
    PublishError,
    PublishInvalid,
    PublishNotFound,
    PublishRateLimited,
)
from .permalinks import is_permalink, record_link
from .preflight import check_publish_ready
from .run import run_publish

__all__ = [
    "PublishConflict",
    "PublishDisabled",
    "PublishError",
    "PublishInvalid",
    "PublishNotFound",
    "PublishRateLimited",
    "check_publish_ready",
    "is_permalink",
    "record_link",
    "run_publish",
]
