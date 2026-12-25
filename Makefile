.PHONY: help setup install test run docker-build docker-run docker-stop clean

help:
	@echo "Wearable Telemetry Pipeline - Available Commands:"
	@echo ""
	@echo "  setup          - Initial project setup (venv + install)"
	@echo "  install        - Install Python dependencies"
	@echo "  test           - Run all tests with pytest"
	@echo "  run            - Run FastAPI service locally"
	@echo "  docker-build   - Build Docker image"
	@echo "  docker-run     - Run service in Docker container"
	@echo "  docker-stop    - Stop the Docker container"
	@echo "  clean          - Clean up generated files"

setup:
	python -m venv venv
	.\venv\Scripts\activate && pip install --upgrade pip && pip install -r requirements-dev.txt

install:
	pip install --upgrade pip
	pip install -r requirements-dev.txt

test:
	pytest tests -q

run:
	python fastapi_service.py

docker-build:
	docker build -t wearable-telemetry-api:latest .

docker-run:
	docker compose up -d

docker-stop:
	docker compose down

clean:
	rm -rf __pycache__ .pytest_cache .coverage htmlcov
	rm -rf build dist *.egg-info
	rm -f *.pyc *.pyo
