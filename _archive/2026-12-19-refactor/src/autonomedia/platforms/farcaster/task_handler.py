# Archived from src/autonomedia/platforms/farcaster/task_handler.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- FarcasterHandler.get_rate_limit_status (was src/autonomedia/platforms/farcaster/task_handler.py:51-59) ---
    async def get_rate_limit_status(self) -> dict:
        return {
            "platform": "farcaster",
            "remaining": None,
            "limit": None,
            "reset_time": None,
            "note": "Neynar's free plan: 10M credits a month; a cast costs 150.",
        }

