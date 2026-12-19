# Archived from src/autonomedia/platforms/nostr/task_handler.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- NostrHandler.get_rate_limit_status (was src/autonomedia/platforms/nostr/task_handler.py:41-49) ---
    async def get_rate_limit_status(self) -> dict:
        return {
            "platform": "nostr",
            "remaining": None,
            "limit": None,
            "reset_time": None,
            "note": "Relays set their own limits; Darkwire's caps pace the notes.",
        }

