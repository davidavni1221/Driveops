# Build from the repo root, so shared/ is visible:
#   docker build -f simulator/Dockerfile .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /srv

COPY simulator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY shared /tmp/shared
RUN pip install --no-cache-dir /tmp/shared && rm -rf /tmp/shared

COPY simulator/generator ./generator
COPY simulator/scenarios ./scenarios
COPY simulator/app ./app

RUN useradd --create-home appuser
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
