# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml README.md ./
COPY finrag ./finrag
COPY evals ./evals
RUN uv venv /opt/venv && VIRTUAL_ENV=/opt/venv uv pip install ".[evals]"

FROM python:3.12-slim AS runtime
RUN useradd --create-home --uid 10001 app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY alembic.ini ./
COPY finrag ./finrag
COPY evals ./evals
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"
# Migrations run as a separate one off task in ECS (see infra/terraform/ecs.tf); locally, compose runs them.
CMD ["uvicorn", "finrag.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
