# syntax=docker/dockerfile:1.7
# DukaanIQ API image. One image runs the API, the Celery worker/beat, the edge sync agent and one-off commands
# (migrations, CLI). Targets:
#   runtime (default) - API + AI (LangChain) + S3 client
#   ml                - runtime + optional gradient-boosting libraries (LightGBM, CatBoost) for ML workers
ARG PYTHON_VERSION=3.13

FROM ghcr.io/astral-sh/uv:0.12 AS uv

FROM python:${PYTHON_VERSION}-slim AS build-base
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./

FROM build-base AS build
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra ai --extra s3
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra ai --extra s3

FROM build-base AS build-ml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra ai --extra s3 --extra ml
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra ai --extra s3 --extra ml

FROM python:${PYTHON_VERSION}-slim AS runtime-base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH" \
    STORAGE_LOCAL_PATH=/data/objects MODEL_ARTIFACT_PATH=/data/models \
    CELERY_BEAT_SCHEDULE_FILE=/data/celery/celerybeat-schedule
RUN groupadd --system --gid 10001 dukaaniq \
 && useradd --system --uid 10001 --gid dukaaniq --home-dir /app --shell /usr/sbin/nologin dukaaniq \
 && mkdir -p /data/objects /data/models /data/celery && chown -R dukaaniq:dukaaniq /data
WORKDIR /app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live',timeout=4).status==200 else 1)"]
# X-Forwarded-For is trusted only from FORWARDED_ALLOW_IPS (uvicorn's default: 127.0.0.1). Behind the cloud reverse
# proxy set it to the proxy; on a shop's local server clients connect directly, so it must stay unset there
# (otherwise any device on the LAN could pick its own IP and sidestep the per-IP login rate limit).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]

FROM runtime-base AS ml
# LightGBM needs the OpenMP runtime.
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY --from=build-ml --chown=dukaaniq:dukaaniq /app /app
USER dukaaniq

FROM runtime-base AS runtime
COPY --from=build --chown=dukaaniq:dukaaniq /app /app
USER dukaaniq
