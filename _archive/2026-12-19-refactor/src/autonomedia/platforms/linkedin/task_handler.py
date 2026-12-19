# Archived from src/autonomedia/platforms/linkedin/task_handler.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- LinkedInHandler._human_like_scroll (was src/autonomedia/platforms/linkedin/task_handler.py:119-127) ---
    async def _human_like_scroll(self, page):
        """Simulate human-like scrolling behavior."""
        scroll_times = random.randint(2, 4)
        for _ in range(scroll_times):
            await asyncio.sleep(random.uniform(0.5, 2.0))
            scroll_distance = random.randint(200, 800)
            await page.evaluate(f"window.scrollBy(0, {scroll_distance});")
            await asyncio.sleep(random.uniform(0.5, 2.0))


# --- LinkedInHandler.extract_title (was src/autonomedia/platforms/linkedin/task_handler.py:128-141) ---
    def extract_title(self, content: str) -> str:
        """Extract title from content (max 300 chars), removing trailing period."""
        title = content.strip()

        # Truncate to the maximum allowed length
        if len(title) > self.FIELD_LIMITS["title"]["max_length"]:
            title = title[: self.FIELD_LIMITS["title"]["max_length"]]

        # Remove trailing period if it exists, as per LinkedIn rules
        if title.endswith("."):
            title = title[:-1]

        return title.strip()


# --- LinkedInHandler.extract_summary (was src/autonomedia/platforms/linkedin/task_handler.py:142-149) ---
    def extract_summary(self, content: str) -> str:
        """Extract summary from remaining content (max 3000 chars)."""
        # For now, just return the content stripped, limited to 3000 chars
        summary = content.strip()
        if len(summary) > self.FIELD_LIMITS["summary"]["max_length"]:
            summary = summary[: self.FIELD_LIMITS["summary"]["max_length"]]
        return summary


# --- LinkedInHandler.extract_tags (was src/autonomedia/platforms/linkedin/task_handler.py:150-168) ---
    def extract_tags(self, content: str) -> list[str]:
        """Extract up to 5 unique tags (max 25 chars each) from content."""
        # Regex to find words following a '#'
        tags_found = re.findall(r"#(\w+)", content)

        unique_tags = []
        for tag in tags_found:
            # Check character limit and uniqueness
            if (
                len(tag) <= self.FIELD_LIMITS["tags"]["max_length"]
                and tag not in unique_tags
            ):
                unique_tags.append(tag)
                # Stop if we have reached the maximum number of tags
                if len(unique_tags) >= self.FIELD_LIMITS["tags"]["max_count"]:
                    break

        return unique_tags


# --- LinkedInHandler.get_rate_limit_status (was src/autonomedia/platforms/linkedin/task_handler.py:204-218) ---
    async def get_rate_limit_status(self) -> dict:
        """Get rate limit status for LinkedIn.

        LinkedIn API has a 100 requests per hour limit.
        Returns configured limits when no active API call available.
        """
        return {
            "platform": "linkedin",
            "remaining": 100,
            "limit": 100,
            "window_seconds": 3600,
            "reset_time": None,
            "note": "LinkedIn has 100 posts per hour limit",
        }

# --- JITTER_FACTOR (was src/autonomedia/platforms/linkedin/task_handler.py:30-31) ---
JITTER_FACTOR = 0.1

