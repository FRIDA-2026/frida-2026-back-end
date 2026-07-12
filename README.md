# Frida 2026 — Back-end

FastAPI backend with Celery task queue and PostgreSQL.

## Stack

**Python 3.13** | FastAPI | SQLAlchemy + Alembic | Celery + Redis + RabbitMQ | PostgreSQL

## Setup

```bash
cp .env.example .env
python -m venv .venv && source .venv/bin/activate
uv sync
alembic upgrade head
```

## Run

```bash
# Docker (recommended)
docker compose up -d

# or local
uvicorn app.main:app --reload
celery -A app.celery_app worker -Q default,large_datasets -l info
```

## Tests

```bash
pytest
```

## API docs

`http://localhost:8000/docs` (OpenAPI/Swagger)
