"""Core modules for autonomedia."""

from autonomedia.core.platform import (
    compose,
    get_handler,
    get_supported_platforms,
    normalize_content,
    register_handler,
)

__all__ = [
    "compose",
    "normalize_content",
    "get_handler",
    "register_handler",
    "get_supported_platforms",
]
