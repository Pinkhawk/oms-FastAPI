.PHONY: help build up down logs shell migrate seed test lint worker beat flower dev

help:
	@echo ""
	@echo "  OfficePulse FastAPI — Dev Commands"
	@echo "  ────────────────────────────────────"
	@echo "  make build    Build Docker images"
	@echo "  make up       Start all services"
	@echo "  make down     Stop all services"
	@echo "  make logs     Follow API logs"
	@echo "  make shell    Shell into API container"
	@echo "  make migrate  Run Alembic migrations"
	@echo "  make seed     Seed initial data"
	@echo "  make test     Run test suite"
	@echo "  make lint     Lint with ruff"
	@echo "  make dev      Run local dev server (uvicorn --reload)"
	@echo "  make worker   Start Celery worker locally"
	@echo "  make beat     Start Celery beat locally"
	@echo "  make flower   Open Flower monitor"
	@echo ""

build:
	docker compose build

up:
	docker compose up -d
	@echo "✅  API    → http://localhost/api/v1"
	@echo "📄  Docs   → http://localhost/docs"
	@echo "🌸  Flower → http://localhost:5555"

down:
	docker compose down

logs:
	docker compose logs -f api

shell:
	docker compose exec api bash

migrate:
	docker compose exec api alembic upgrade head

seed:
	docker compose exec api python scripts/seed.py

test:
	pip install pytest pytest-asyncio httpx aiosqlite pytest-cov --quiet
	pytest tests/ -v --tb=short

lint:
	ruff check app/ --ignore E501

dev:
	uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

worker:
	celery -A app.tasks worker --loglevel=info

beat:
	celery -A app.tasks beat --loglevel=info

flower:
	celery -A app.tasks flower --port=5555
