# Archived from src/autonomedia/core/platform/__init__.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- normalize_content (was src/autonomedia/core/platform/__init__.py:89-141) ---
async def normalize_content(content: str, options: dict[str, Any] | None = None) -> str:
    """Normalize content for posting across all platforms.

    Normalization includes:
    - Markdown stripping
    - Whitespace normalization
    - Field extraction (title, summary, tags)
    - Platform-specific adjustments

    Args:
        content: Raw content to normalize
        options: {
            "platform": str,
            "extract_title": bool,
            "extract_summary": bool,
            "extract_tags": bool,
            "max_title_length": int,
            "max_summary_length": int,
        }

    Returns:
        Normalized content ready for posting
    """
    options = options or {}
    platform = options.get("platform", "x")

    # Normalize whitespace
    content = content.strip()
    content = re.sub(r"\s+", " ", content)

    # Save original content before truncation
    original_content = content

    # Extract title if requested
    if options.get("extract_title", True):
        max_title_length = options.get("max_title_length", 300)
        title = content[:max_title_length].strip()
        content = title

    # Extract summary if requested and original content is longer than title
    if options.get("extract_summary", True) and len(original_content) > 300:
        max_summary_length = options.get("max_summary_length", 3000)
        summary = original_content[:max_summary_length].strip()
        if summary:
            content = f"{title}\n\n{summary}" if "title" in locals() else content
    # Platform-specific normalization
    if platform == "linkedin":
        # Remove trailing period from title if present
        content = content.rstrip(".")

    return content


# --- compose (was src/autonomedia/core/platform/__init__.py:142-210) ---
async def compose(
    content: str, options: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Compose content on a platform without publishing it.

    Args:
        content: Raw draft text
        options: {
            "platform": str, (required)
            "article_link": Optional[str],
            "hashtags": Optional[list],
            "tags": Optional[list],
            "no_summary": bool,
            "browser_data_dir": str,
            "task_id": Optional[str],
        }

    Returns:
        ``{"status": "composed" | "error", "platform", "content", "result"|"error"}``

    Raises:
        ValueError: If platform or content is invalid
    """
    if not options:
        raise ValueError("Options dictionary is required")

    if "platform" not in options:
        raise ValueError("Platform must be specified in options")

    if not content or not content.strip():
        raise ValueError("Content cannot be empty")

    platform_name = options.get("platform")
    browser_data_dir = options.get("browser_data_dir", str(settings.browser_data_dir))
    task_id = options.get("task_id")

    normalized_content = await normalize_content(content, options)
    options["normalized_content"] = normalized_content

    try:
        handler = get_handler(platform_name, browser_data_dir, task_id)
        result = await handler.compose(normalized_content, options)
        logger.info(
            f"Composed for {platform_name}: {normalized_content[:50]}..."
        )
        return {
            "status": "composed",
            "platform": platform_name,
            "content": normalized_content,
            "result": result,
        }
    except ValueError as e:
        logger.error(f"Validation error composing for {platform_name}: {e}")
        return {
            "status": "error",
            "platform": platform_name,
            "content": normalized_content,
            "error": str(e),
        }
    except Exception as e:
        logger.error(f"Failed to compose for {platform_name}: {e}")
        return {
            "status": "error",
            "platform": platform_name,
            "content": normalized_content,
            "error": str(e),
        }


# --- register_handler (was src/autonomedia/core/platform/__init__.py:211-225) ---
def register_handler(platform_name: str, handler_class: type[PlatformHandler]) -> None:
    """Register a new platform handler.

    This allows dynamic registration of new platform handlers without
    modifying this module.

    Args:
        platform_name: Name of the platform
        handler_class: Handler class to register
    """
    _ensure_handlers_registered()
    HANDLERS[platform_name.lower()] = handler_class
    logger.info(f"Registered new handler: {platform_name}")


# --- PLATFORM_CONSTRAINTS (was src/autonomedia/core/platform/__init__.py:229-310) ---
PLATFORM_CONSTRAINTS: dict[str, dict[str, Any]] = {
    "linkedin": {
        "title": {"max_length": 300, "has_period": False},
        "summary": {"max_length": 3000, "has_period": True},
        "tags": {"max_count": 5, "max_length": 25},
        "post_delay": {"min": 5, "max": 10},
        "tone": "Professional, informative, business-appropriate",
        "tone_description": (
            "Formal yet engaging, suitable for professional networking and "
            "industry insights"
        ),
        "rate_limit": {
            "interval": "5 minutes",
            "posts_per_day": 28,
            "description": "Recommended: 1-2 posts per day",
        },
        "authentication": {
            "type": "OAuth 2.0",
            "storage": "persistent browser profile",
            "requires_refresh": True,
            "required_fields": ["profile"],
        },
        "formatting": {
            "fields_required": ["title", "summary", "tags"],
            "paragraph_breaks_allowed": True,
            "emoji_policy": (
                "Professional emojis only (dots for bullets, checkmarks for checklists)"
            ),
        },
    },
    "x": {
        "tweet": {"max_length": 280},
        "thread_starter": {"max_length": 100},
        "thread_continuation": {"max_length": 100},
        "hashtags": {"max_count": 3, "max_length": 25},
        "post_delay": {"min": 5, "max": 10},
        "tone": "Punchy, engaging, conversational",
        "tone_description": (
            "Short, impactful, opinionated or informative hook required"
        ),
        "rate_limit": {
            "interval": "Daily",
            "posts_per_day": 10,
            "description": "Depends on API tier - free tier has limited requests",
        },
        "authentication": {
            "type": "OAuth 2.0",
            "storage": "persistent browser profile",
            "requires_refresh": True,
            "required_fields": ["profile"],
        },
        "formatting": {
            "fields_required": ["content"],
            "paragraph_breaks_allowed": False,
            "emoji_policy": "Friendly emojis, few and punchy",
        },
    },
    "mastodon": {
        "toot": {"max_length": 500},
        "status": {"max_length": 500},
        "note": {"max_length": 500},
        "post_delay": {"min": 3, "max": 8},
        "tone": "Neutral, informative, community-focused",
        "tone_description": "Conversational, community-driven, slower pace than X",
        "rate_limit": {
            "interval": "2 minutes",
            "posts_per_day": 30,
            "description": "Unlimited for most instances",
        },
        "authentication": {
            "type": "OAuth 2.0",
            "storage": "persistent browser profile",
            "requires_refresh": True,
            "required_fields": ["profile"],
        },
        "formatting": {
            "fields_required": ["content"],
            "paragraph_breaks_allowed": True,
            "emoji_policy": "Same as X, can use more due to length",
        },
    },
}


# --- get_platform_constraints (was src/autonomedia/core/platform/__init__.py:311-322) ---
def get_platform_constraints(platform_name: str) -> dict[str, Any] | None:
    """Get platform constraints for a specific platform.

    Args:
        platform_name: Name of the platform (linkedin, x, mastodon).

    Returns:
        Dictionary of constraints for the platform, or None if unknown.
    """
    return PLATFORM_CONSTRAINTS.get(platform_name)


# --- adapt_content_for_platform (was src/autonomedia/core/platform/__init__.py:323-348) ---
def adapt_content_for_platform(content: str, platform: str) -> str:
    """Adapt content for a specific platform.

    Args:
        content: Original content to adapt
        platform: Target platform (linkedin, x, mastodon)

    Returns:
        Platform-adapted content
    """
    if platform == "linkedin":
        # Extract title (first ~200 chars) and keep as-is
        return content[:2000] if len(content) > 2000 else content
    elif platform == "x":
        # Truncate to 280 chars with ellipsis if needed
        if len(content) > 280:
            return content[:277] + "..."
        return content
    elif platform == "mastodon":
        # Truncate to 500 chars with ellipsis if needed
        if len(content) > 500:
            return content[:497] + "..."
        return content
    return content


# --- get_supported_platforms (was src/autonomedia/core/platform/__init__.py:349-358) ---
def get_supported_platforms() -> list[str]:
    """Get list of supported platforms.

    Returns:
        List of platform names
    """
    _ensure_handlers_registered()
    return sorted(HANDLERS.keys())

