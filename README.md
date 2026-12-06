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

For Docker Compose, set `LAYA_API_KEY` in the local `.env` file or inject it through
the deployment environment. Use a generated secret, for example from
`openssl rand -hex 32`. Compose passes that key to the Frida API and Laya and
routes inference over the Docker network. Laya has no published host port.
For a standalone local Laya process, set the same key in the environments of
both services and configure `LAYA_API_URL` for the address used locally.

```bash
# Docker (recommended)
docker compose up -d

# or local
uvicorn app.main:app --reload
celery -A app.core.celery_app worker -Q small_datasets,large_datasets,notifications -l info
```

## Tests

```bash
pytest
```

## API docs

`http://localhost:8000/docs` (OpenAPI/Swagger)

## Local development with Celery

Dataset uploads are processed asynchronously: the API saves the encrypted upload and enqueues a Celery
chain (`process_dataset_task` → `anonymize_and_persist_task`, see `app/tasks/dataset.py`); the anonymized
CSV lands on disk once the chain finishes, and `GET /datasets/{id}/download` serves it. Running this
locally means running the broker, the result backend, and at least one worker alongside the API.

### Required services

| Service | Purpose | Default local port |
|---|---|---|
| PostgreSQL | primary datastore | 5432 |
| RabbitMQ | Celery broker (`CELERY_BROKER_URL`) | 5672 (AMQP), 15672 (management UI) |
| Redis | Celery result backend + encryption-key store (`CELERY_RESULT_BACKEND`, `REDIS_URL`) | 6379 |

`docker compose up -d` starts all three (plus the API, the three workers below, and
[Flower](https://flower.readthedocs.io/) at `http://localhost:5555` for queue monitoring). To run
services individually instead, at minimum start Postgres, Redis, and RabbitMQ before starting the API
or any worker.

### Broker/backend configuration

Set in `.env` (see `.env.example`):

```bash
CELERY_BROKER_URL=amqp://guest:guest@localhost:5672//
CELERY_RESULT_BACKEND=redis://localhost:6379/0
REDIS_URL=redis://localhost:6379/0
```

(Inside Docker, these point at the `rabbitmq`/`redis` service names instead of `localhost` — see
`.env.docker`.)

### Required environment variables

Beyond the DB settings already covered in Setup, background processing needs:

- `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `REDIS_URL` — above.
- `ACCESS_TOKEN_SECRET_KEY`, `REFRESH_TOKEN_SECRET_KEY`, `EMAIL_TOKEN_SECRET_KEY` — any non-empty string
  locally; the API won't start without them.
- `ENCRYPTION_KEY_TTL_SECONDS` — how long an upload's AES key survives in Redis while it's queued
  (defaults to 15 minutes).
- `LARGE_DATASET_THRESHOLD_MB`, `MAX_UPLOAD_SIZE_MB`, `POLARS_MAX_MEMORY_MB` — dataset-size routing and
  guardrails; the defaults in `.env.example` are fine for local dev.

### Starting the workers

Three queues exist (`app/core/celery_app.py`), routed by dataset size and by task type — small and large
datasets are isolated so one large file can't starve small ones, and certificate emails run on their own
queue so a backlog there never blocks dataset processing:

```bash
# one worker covering everything (simplest for local dev)
celery -A app.core.celery_app worker -Q small_datasets,large_datasets,notifications -l info

# or mirror production's separate workers (see docker-compose.yaml)
celery -A app.core.celery_app worker -Q small_datasets -l info
celery -A app.core.celery_app worker -Q large_datasets -l info
celery -A app.core.celery_app worker -Q notifications -l info
```

### Running the API

```bash
uvicorn app.main:app --reload
```

### End-to-end: upload → processing → download

With Postgres/Redis/RabbitMQ, a worker, and the API all running, and `RUN_SEED_DATA=true` (seeds a
`client@client.com` / `client` dev user — see `scripts/seed.py`):

```bash
# 1. Log in
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "client@client.com", "password": "client"}' | jq -r .access_token)

# 2. Create the dataset (metadata only)
DATASET_ID=$(curl -s -X POST http://localhost:8000/api/v1/datasets/ \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
        "title": "Sample dataset",
        "abstract": "A small demo dataset.",
        "description": "Used to exercise the upload -> process -> download flow.",
        "keywords": ["demo", "sample", "fixture"],
        "owners": [{"first_name": "Demo", "last_name": "Owner"}]
      }' | jq -r .id)

# 3. Upload + anonymize (using the committed test fixture as a stand-in for a real upload)
TASK_ID=$(curl -s -X POST "http://localhost:8000/api/v1/anonymization/$DATASET_ID/proportional" \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@tests/fixtures/sample.csv;type=text/csv" \
  -F "columns=name,email" \
  -F "alpha=0.5" | jq -r .task_id)

# 4. Poll task status until it reports SUCCESS
curl -s "http://localhost:8000/api/v1/tasks/$TASK_ID" -H "Authorization: Bearer $TOKEN"

# 5. Download the anonymized result
curl -s "http://localhost:8000/api/v1/datasets/$DATASET_ID/download" \
  -H "Authorization: Bearer $TOKEN" -o anonymized.csv
```

`GET /api/v1/health/ping`, `/health/db`, and `/health/redis` are useful to sanity-check that the API can
reach its dependencies before trying the flow above.

## License

Copyright 2026 Universidade Estadual do Ceará (UECE).

Source code is licensed under the [Apache License 2.0](LICENSE). Documentation in `docs/` is licensed under [CC BY 4.0](docs/LICENSE). See [NOTICE](NOTICE).
