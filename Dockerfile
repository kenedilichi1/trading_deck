# The same image runs on the Mac (Docker Desktop) and on the Linux server.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    DESK_ROOT=/app

WORKDIR /app

# Dependencies first so code changes don't reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev

RUN useradd --create-home --uid 1000 desk && mkdir -p /app/runtime && chown desk /app/runtime
USER desk

ENV PATH="/app/.venv/bin:$PATH"
CMD ["desk", "check"]
