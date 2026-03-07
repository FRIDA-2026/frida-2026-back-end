#!/bin/sh

echo "Environment: $APP_ENV"

echo "Running migrations with retry..."

until /app/.venv/bin/alembic upgrade head; do
  echo "Database not ready yet, retrying in 2s..."
  sleep 2
done

echo "Migrations completed"

echo "Running migrations..."
/app/.venv/bin/alembic upgrade head

if [ "$APP_ENV" = "docker" ]; then
  echo "Running development seeds..."
  /app/.venv/bin/python -m scripts.seed
  
fi

echo "Starting API..."

exec /app/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000