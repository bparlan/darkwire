"""Every per-platform table covers exactly the registered platforms (audit B4).

``core/config/platforms.PLATFORM_META`` is the one list of platforms, and
``core.platform.handler_classes`` the one map of composer handlers. The
tables below hold real per-platform data, so they cannot be derived; this
test makes adding a platform in only some of them fail loudly instead.
"""

from autonomedia import apis
from autonomedia.ai import freellmapi
from autonomedia.apis import buffer
from autonomedia.content import render
from autonomedia.core.config.platforms import PLATFORM_META, PLATFORMS
from autonomedia.core.config.registry import API_PLATFORMS
from autonomedia.core.platform import handler_classes
from autonomedia.publish.preflight import PUBLISHABLE_PLATFORMS
from autonomedia.scheduler import compose

ALL = set(PLATFORM_META)


def test_the_platform_list_and_the_handler_map_agree():
    assert set(PLATFORMS) == ALL
    assert set(handler_classes()) == ALL
    assert set(compose.HANDLERS) == ALL
    assert set(render._HANDLERS) == ALL
    assert set(PUBLISHABLE_PLATFORMS) == ALL


def test_per_platform_data_covers_every_platform():
    assert set(render._LIMIT_KEYS) == ALL
    assert set(freellmapi._PLATFORM_STYLE) == ALL
    assert set(apis.clients()) == ALL


def test_buffer_and_api_tables_name_only_known_platforms():
    assert set(buffer.SERVICES) <= ALL
    assert set(buffer.LABELS) == set(buffer.SERVICES)
    assert set(API_PLATFORMS) <= ALL


def test_importing_the_scheduler_never_imports_publish():
    """The scheduler -> publish edge lives only in the entry points (B4)."""
    import subprocess
    import sys

    code = (
        "import sys, autonomedia.scheduler, autonomedia.scheduler.loop;"
        "print(any(m.split('.')[:2] == ['autonomedia', 'publish']"
        " for m in sys.modules))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "False"
