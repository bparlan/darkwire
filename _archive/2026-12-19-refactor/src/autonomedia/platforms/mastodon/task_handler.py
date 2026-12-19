# Archived from src/autonomedia/platforms/mastodon/task_handler.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- MastodonHandler.extract_hashtags (was src/autonomedia/platforms/mastodon/task_handler.py:79-104) ---
    def extract_hashtags(self, content: str) -> list:
        """Extract hashtags from content.

        Rules:
        - Max 5 hashtags
        - Format: #Hashtag (camelCase)
        - No duplicates
        """
        # Extract hashtags
        hashtags = re.findall(r"#(\w+)", content)

        # Deduplicate and limit
        seen = set()
        formatted_hashtags = []

        for tag in hashtags[: self.FIELD_LIMITS["tags"]["max_count"]]:
            if tag in seen:
                continue
            seen.add(tag)

            # Format: #Hashtag (camelCase)
            formatted_tag = f"#{tag[0].upper()}{tag[1:]}"
            formatted_hashtags.append(formatted_tag)

        return formatted_hashtags


# --- MastodonHandler.extract_article_link (was src/autonomedia/platforms/mastodon/task_handler.py:105-115) ---
    def extract_article_link(self, content: str) -> str:
        """Extract and preserve article link at the end."""
        # Look for common URL patterns (http/https)
        url_pattern = r"https?://[^\s]+"
        urls = re.findall(url_pattern, content)

        if urls:
            # Return the last URL found
            return urls[-1]
        return ""


# --- MastodonHandler.get_rate_limit_status (was src/autonomedia/platforms/mastodon/task_handler.py:166-182) ---
    async def get_rate_limit_status(self) -> dict:
        """Get rate limit status for Mastodon.

        Mastodon instances typically don't have strict rate limits, but we return
        None values to indicate this. Operators should use polite posting intervals.
        """
        return {
            "platform": "mastodon",
            "remaining": None,
            "limit": None,
            "reset_time": None,
            "note": (
                "Mastodon has no strict rate limits; use polite posting "
                "intervals (1-2s between posts)"
            ),
        }

