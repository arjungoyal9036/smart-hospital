# syntax=docker/dockerfile:1
# Platform image. Locally it runs the broker and the telemetry collector. In Azure it is deployed only as the
# `broker` container app when Azure Service Bus is unavailable (useServiceBus=false in main.bicep).
# One image, two roles - the compose `command` chooses the module:
#   broker    -> devplatform.broker.main:app     (local stand-in for Azure Service Bus)
#   telemetry -> devplatform.telemetry.main:app  (local stand-in for Application Insights)
# Build context: repository root.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 SH_DATA_DIR=/tmp/sh-data
WORKDIR /app
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=app:app common ./common
COPY --chown=app:app events ./events
COPY --chown=app:app devplatform ./devplatform

USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# Default role; docker-compose overrides the module per container.
CMD ["uvicorn", "devplatform.broker.main:app", "--host", "0.0.0.0", "--port", "8000"]
