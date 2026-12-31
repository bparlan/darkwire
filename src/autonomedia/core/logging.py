"""Structured JSON logging for the Autonomedia runtime.

Operators and tooling consume one JSON object per line: every record carries
a UTC timestamp, level, logger name and message, plus whatever ``extra``
context the call site attached. :func:`log_health_metric` emits health
samples as the same shape so monitoring never has to scrape prose.

The long-running process (:func:`runtime_logging`) also writes every record
to ``storage/logs/autonomedia.jsonl``, rotated by size. One-off CLI commands
log to stderr only: one writer per file keeps rotation safe.
"""

import json
import logging
import sys
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, TextIO

_STANDARD_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", None, None).__dict__
) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    """Render a log record as a single-line JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialise the record, its ``extra`` fields and any exception as JSON."""
        timestamp = datetime.fromtimestamp(record.created, UTC)
        payload: dict[str, Any] = {
            "ts": timestamp.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(
    level: int = logging.INFO,
    stream: TextIO | None = None,
    *,
    log_file: Path | None = None,
    max_bytes: int = 10 * 1024 * 1024,
    backups: int = 5,
    stream_level: int = logging.NOTSET,
) -> None:
    """Install the JSON formatter on the root logger.

    Replaces (and closes) any existing root handlers so repeated calls stay
    idempotent. ``log_file`` adds a size-rotated copy of every record;
    ``stream_level`` lets the stream carry less than the file.
    """
    formatter = JsonFormatter()
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(formatter)
    handler.setLevel(stream_level)
    handlers: list[logging.Handler] = [handler]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=max_bytes,
            backupCount=backups,
            encoding="utf-8",
            delay=True,
        )
        file_handler.setFormatter(formatter)
        handlers.append(file_handler)
    root = logging.getLogger()
    for old in root.handlers:
        old.close()  # a StreamHandler leaves its stream open; a file closes
    root.handlers[:] = handlers
    root.setLevel(level)
    for name in ("httpx", "httpcore"):  # request URLs can carry tokens: no INFO
        logging.getLogger(name).setLevel(logging.WARNING)


def runtime_logging(level: int = logging.INFO) -> None:
    """Logging for the app or standalone scheduler: stderr plus the JSONL file.

    Started by launchd or ``autonomedia-ideas start``, stderr goes to a file nothing
    rotates, so it carries only warnings and errors there; the JSONL file has
    everything.
    """
    from autonomedia.core.config import settings

    configure_logging(
        level,
        log_file=settings.log_file,
        max_bytes=settings.log_max_bytes,
        backups=settings.log_backups,
        stream_level=logging.WARNING
        if settings.launched_by != "hand"
        else logging.NOTSET,
    )


def get_logger(name: str) -> logging.Logger:
    """Return a logger by name; callers use the ``autonomedia.*`` namespace."""
    return logging.getLogger(name)


def log_health_metric(
    logger: logging.Logger,
    name: str,
    value: float | int | str | bool,
    **labels: Any,
) -> None:
    """Emit one health sample as a structured event."""
    logger.info(
        "health metric",
        extra={
            "event": "health_metric",
            "metric": name,
            "value": value,
            "labels": labels,
        },
    )
