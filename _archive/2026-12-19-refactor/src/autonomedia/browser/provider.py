# Archived from src/autonomedia/browser/provider.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- BrowserProvider._human_delay (was src/autonomedia/browser/provider.py:77-80) ---
    async def _human_delay(self) -> None:
        """Randomized delay to simulate human timing."""
        await asyncio.sleep(random.uniform(0.5, 2.5))

