# syntax=docker/dockerfile:1
# Smart Hospital - gateway
# Build context: repository root, e.g.  docker build -f gateway/Dockerfile -t gateway .
FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SH_DATA_DIR=/tmp/sh-data \
    SERVICE_NAME=gateway \
    OTEL_SERVICE_NAME=gateway

WORKDIR /app

# Non-root user (fixed uid so volume permissions are predictable)
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app

# Dependencies first for layer caching (pinned versions in requirements.txt)
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Only the code this component needs
COPY --chown=app:app common ./common
COPY --chown=app:app events ./events
COPY --chown=app:app gateway ./gateway
COPY --chown=app:app frontend ./frontend

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
