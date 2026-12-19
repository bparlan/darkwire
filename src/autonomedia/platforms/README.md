# `platforms/`

One Playwright handler per platform (`<platform>/task_handler.py`), subclassing
`core.platform.base.PlatformHandler`. A handler formats a post (`format_post`)
and types it into the composer (`compose`). It never submits:
`tests/unit/test_no_publish_surface.py` fails if a handler clicks anything but
composer entry points. Only `publish/browser_flow.py` clicks Publish.

The Farcaster, Nostr and Lens handlers only format: their `compose` refuses,
because those platforms post through `apis/`.
