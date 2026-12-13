# Multi-stage production Dockerfile for Google Cloud Run
# Source: https://cloud.google.com/run/docs/container-contract
# Source: https://docs.astral.sh/uv/guides/integration/docker/

FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.9.7 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Install production dependencies first for optimal Docker layer caching
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project --no-dev

# Copy application source and install non-editably into .venv
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim AS runtime

RUN groupadd --gid 10001 appgroup \
    && useradd --uid 10001 --gid appgroup --shell /usr/sbin/nologin --create-home appuser

WORKDIR /app

# Keep .venv read-only for the non-root runtime user (owned by root:root)
COPY --from=builder /app/.venv /app/.venv
RUN chmod -R a-w /app/.venv

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

USER appuser

EXPOSE 8080

# Single worker process is required for V1 in-memory room & WebSocket state.
# --proxy-headers respects Cloud Run GFE forwarded headers; --ws-max-size caps frame size.
CMD ["sh", "-c", "exec uvicorn wiki_chase.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1 --proxy-headers --forwarded-allow-ips='*' --ws-max-size 16384 --no-server-header"]
