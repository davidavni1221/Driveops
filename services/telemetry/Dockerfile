# Build from the repo root, so shared/ is visible:
#   docker build -f services/telemetry/Dockerfile .
FROM python:3.12-slim

# No .pyc files; print logs immediately instead of buffering them.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /srv

# Dependencies first: this layer is cached until requirements.txt changes.
COPY services/telemetry/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY shared /tmp/shared
RUN pip install --no-cache-dir /tmp/shared && rm -rf /tmp/shared

COPY services/telemetry/app ./app

# Run as a regular user, not root. /data holds this service's SQLite file.
RUN useradd --create-home appuser && mkdir /data && chown appuser /data
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
