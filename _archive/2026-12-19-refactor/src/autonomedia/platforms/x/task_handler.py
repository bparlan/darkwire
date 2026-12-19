# Archived from src/autonomedia/platforms/x/task_handler.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- XHandler._get_random_ua_for_browser (was src/autonomedia/platforms/x/task_handler.py:38-42) ---
    def _get_random_ua_for_browser(self) -> str:
        """Selects a random user agent from BrowserProvider's list."""
        # Accessing USER_AGENTS directly from BrowserProvider class
        return random.choice(BrowserProvider.USER_AGENTS)


# --- XHandler.extract_hashtags (was src/autonomedia/platforms/x/task_handler.py:62-87) ---
    def extract_hashtags(self, content: str) -> list[str]:
        """Extract hashtags from content.

        Rules:
        - Max 3 hashtags
        - Format: #Hashtag (camelCase)
        - No duplicates
        """
        # Extract hashtags
        hashtags = re.findall(r"#(\w+)", content)

        # Deduplicate and limit
        seen = set()
        formatted_hashtags = []

        for tag in hashtags[: self.FIELD_LIMITS["hashtags"]["max_count"]]:
            if tag in seen:
                continue
            seen.add(tag)

            # Format: #Hashtag (camelCase)
            formatted_tag = f"#{tag[0].upper()}{tag[1:]}"
            formatted_hashtags.append(formatted_tag)

        return formatted_hashtags


# --- XHandler.preserve_article_link (was src/autonomedia/platforms/x/task_handler.py:95-105) ---
    def preserve_article_link(
        self, content: str, article_link: str | None = None
    ) -> str:
        """Preserve article link at the end of the tweet."""
        if not article_link:
            return content

        # Ensure link is at the end
        link = f"\n\n{article_link}"
        return content.rstrip() + link


# --- XHandler.get_rate_limit_status (was src/autonomedia/platforms/x/task_handler.py:146-160) ---
    async def get_rate_limit_status(self) -> dict:
        """Get rate limit status for X (Twitter).

        X API has a 300 tweets per 3 hours limit.
        Returns configured limits when no active session available.
        """
        return {
            "platform": "x",
            "remaining": 300,
            "limit": 300,
            "window_seconds": 10800,
            "reset_time": None,
            "note": "X has 300 tweets per 3-hour window limit",
        }

