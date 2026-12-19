"""``autonomedia-scheduler`` / ``python -m autonomedia.scheduler``: the loop alone.

This entry module is where the scheduler meets ``publish``: it hands
``publish.run_publish`` to the loop. Nothing in the ``scheduler`` package
imports ``publish`` (audit item B4); import this module only to run it.
"""

from autonomedia.core.config import load_settings
from autonomedia.core.logging import configure_logging
from autonomedia.publish import run_publish
from autonomedia.scheduler.loop import run_standalone


def main() -> None:
    """Run the scheduler loop until interrupted."""
    load_settings()
    configure_logging()
    run_standalone(publisher=run_publish)


if __name__ == "__main__":
    main()
