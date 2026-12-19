"""Configuration package: re-exports settings, the registry and platform metadata."""

from . import registry as registry
from .platforms import CONNECTABLE_PLATFORMS as CONNECTABLE_PLATFORMS
from .platforms import PLATFORM_META as PLATFORM_META
from .platforms import PLATFORMS as PLATFORMS
from .platforms import PlatformSpec as PlatformSpec
from .settings import (
    DEFAULT_BROWSER_DATA_DIR as DEFAULT_BROWSER_DATA_DIR,
)
from .settings import DEFAULT_DB_PATH as DEFAULT_DB_PATH
from .settings import PROJECT_ROOT as PROJECT_ROOT
from .settings import Settings as Settings
from .settings import load_settings as load_settings
from .settings import project_path as project_path
from .settings import settings as settings
