# syntax=docker/dockerfile:1
# Smart Hospital - doctor-staff-service
# Build context: repository root, e.g.  docker build -f services/doctor_staff/Dockerfile -t doctor-staff-service .
FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SH_DATA_DIR=/tmp/sh-data \
    SERVICE_NAME=doctor-staff-service \
    OTEL_SERVICE_NAME=doctor-staff-service

WORKDIR /app

# Non-root user (fixed uid so volume permissions are predictable)
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app

# Dependencies first for layer caching (pinned versions in requirements.txt)
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Only the code this component needs
COPY --chown=app:app common ./common
COPY --chown=app:app events ./events
COPY --chown=app:app services/__init__.py ./services/__init__.py
COPY --chown=app:app data/seed ./data/seed
COPY --chown=app:app services/doctor_staff ./services/doctor_staff

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "services.doctor_staff.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
