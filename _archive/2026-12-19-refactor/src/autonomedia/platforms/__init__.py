# Archived from src/autonomedia/platforms/__init__.py on 2026-12-19 (step 3 refactor): no caller in src/,
# tests/ or scripts/. Frozen history: never imported.

# --- get_linkedin_handler (was src/autonomedia/platforms/__init__.py:5-8) ---
def get_linkedin_handler():
    from autonomedia.platforms.linkedin.task_handler import LinkedInHandler

    return LinkedInHandler


# --- get_x_handler (was src/autonomedia/platforms/__init__.py:9-14) ---
def get_x_handler():
    from autonomedia.platforms.x.task_handler import XHandler

    return XHandler


# --- __all__ (was src/autonomedia/platforms/__init__.py:15-17) ---
__all__ = ["get_linkedin_handler", "get_x_handler"]

