FROM python:3.13-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY fastapi_service.py overview.py records.py ./
COPY dashboard/index.html dashboard/

# Not root, so a problem in the API can't change the container
RUN useradd --no-create-home --uid 1000 appuser
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/', timeout=5)"]

CMD ["uvicorn", "fastapi_service:app", "--host", "0.0.0.0", "--port", "8000"]
