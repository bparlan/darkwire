# Archived from src/autonomedia/core/platform/base.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- PlatformHandler.get_rate_limit_status (was src/autonomedia/core/platform/base.py:210-218) ---
    @abstractmethod
    async def get_rate_limit_status(self) -> dict:
        """Get rate limit status for the platform.

        Returns:
            Dict with remaining, limit, and reset_time fields
        """
        pass


# --- PlatformHandler._validate_session_health (was src/autonomedia/core/platform/base.py:259-290) ---
    async def _validate_session_health(
        self, page: Any, login_indicators: list | None = None
    ) -> bool:
        """Validate session health and authentication status.

        Args:
            page: Browser page object
            login_indicators: Optional list of selectors to check for login indicators

        Returns:
            True if session is healthy, False otherwise
        """
        if login_indicators is None:
            login_indicators = [re.compile(r"Log in|Sign in|Join", re.IGNORECASE)]

        try:
            login_indicators = await page.get_by_role(
                "link", name=login_indicators
            ).count()

            if login_indicators > 0:
                self.log_event(
                    "Session health check failed: Auth expired", level="error"
                )
                return False

            self.log_event("Session health verified")
            return True
        except Exception as e:
            self.log_event(f"Session health check failed: {str(e)}", level="error")
            return False

