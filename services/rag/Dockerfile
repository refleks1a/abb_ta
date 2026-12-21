# syntax=docker/dockerfile:1
# Build context: repository root (the service depends on the shared contracts package).

FROM ghcr.io/astral-sh/uv:0.12 AS uv

FROM python:3.14-slim AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# Third-party dependencies first, so source edits don't invalidate this layer.
COPY pyproject.toml uv.lock ./
COPY packages/contracts/pyproject.toml packages/contracts/
COPY services/api/pyproject.toml services/api/
COPY services/rag/pyproject.toml services/rag/
COPY scraper/pyproject.toml scraper/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package abb-rag --no-install-workspace

COPY packages/contracts packages/contracts
COPY services/rag services/rag
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package abb-rag --no-editable

FROM python:3.14-slim
RUN useradd --system --uid 10001 --no-create-home app
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER app
EXPOSE 8001
CMD ["sh", "-c", "python -m abb_rag.migrate && exec uvicorn abb_rag.main:create_app --factory --host 0.0.0.0 --port 8001 --timeout-keep-alive 30"]
