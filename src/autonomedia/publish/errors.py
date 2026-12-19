"""Why a publish request was refused, as exceptions the web layer maps to HTTP."""


class PublishButtonMissing(RuntimeError):
    """No submit control appeared: nothing was clicked."""


class PublishError(RuntimeError):
    """A publish request the API should refuse with a 4xx."""

    status_code = 409


class PublishDisabled(PublishError):
    """Raised when publishing is switched off (``PUBLISH_ENABLED=false``)."""

    status_code = 409


class PublishNotFound(PublishError):
    """Raised when the content or idea a request names does not exist."""

    status_code = 404


class PublishInvalid(PublishError):
    """Raised when a request carries a value that cannot be accepted."""

    status_code = 422


class PublishConflict(PublishError):
    """Raised when the content's state or setup does not allow the request."""

    status_code = 409


class PublishRateLimited(PublishError):
    """Raised when a posting cap, gap or minimum interval blocks it."""

    status_code = 429
