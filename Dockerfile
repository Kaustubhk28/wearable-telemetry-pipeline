# Multi-stage Dockerfile for Wearable Telemetry FastAPI Service
FROM python:3.11-slim as builder

LABEL maintainer="your-email@example.com"
LABEL description="Wearable Telemetry API - Wi-R IoT Data Pipeline"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install -r requirements.txt

FROM python:3.11-slim

RUN groupadd -r appuser && useradd -r -g appuser appuser

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app

COPY data_simulator.py .
COPY fastapi_service.py .
COPY .env.example .env

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app \
    AWS_REGION=us-east-1 \
    API_HOST=0.0.0.0 \
    API_PORT=8000

RUN chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import requests; requests.get('http://localhost:8000/health', timeout=5)"

CMD ["uvicorn", "fastapi_service:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]