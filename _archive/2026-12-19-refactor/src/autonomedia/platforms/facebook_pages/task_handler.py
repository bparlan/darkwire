# Archived from src/autonomedia/platforms/facebook_pages/task_handler.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- FacebookPagesHandler.get_rate_limit_status (was src/autonomedia/platforms/facebook_pages/task_handler.py:136-144) ---
    async def get_rate_limit_status(self) -> dict:
        return {
            "platform": "facebook_pages",
            "remaining": None,
            "limit": None,
            "reset_time": None,
            "note": "Publish is gated by PUBLISH_ENABLED and PUBLISH_PLATFORMS.",
        }

