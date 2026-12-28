# Darkwire for a server that other programs share (docs/deployment_guide.md).
# No browser, no secret and no data inside; versions are fixed by fingerprint.

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.12.16-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# The dependencies first: they change less often than the code.
COPY pyproject.toml uv.lock README.md ./
COPY src/autonomedia/__init__.py src/autonomedia/__init__.py
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    uv sync --locked --no-dev --no-cache --no-install-project

COPY src src
COPY frontend frontend
COPY .env.example .env.example
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    uv sync --locked --no-dev --no-cache \
 && useradd --uid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin darkwire \
 && install -d -o darkwire -g darkwire -m 0700 \
    runtime runtime/backups runtime/media runtime/socket storage storage/logs

# These two are the safety of a copy: no port, and "live" only where it was
# switched on. compose.yaml sets them again.
ENV AUTONOMEDIA_SOCKET=/app/runtime/socket/darkwire.sock AUTONOMEDIA_PLACE=server
ENV PATH=/app/.venv/bin:$PATH

USER 10001:10001
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD ["python", "-m", "autonomedia.web.ping"]
CMD ["autonomedia"]
