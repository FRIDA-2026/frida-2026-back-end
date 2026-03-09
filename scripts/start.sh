#!/bin/sh

echo "Environment: $APP_ENV"

echo "Running migrations with retry..."

until /app/.venv/bin/alembic upgrade head ; do
  echo "Database not ready yet, retrying in 2s..."
  sleep 2
done

echo "Migrations completed"

IF_SEED=$(echo "$RUN_SEED_DATA" | tr '[:upper:]' '[:lower:]')

if [ "$IF_SEED" = "true" ]; then
  echo "Running development seeds..."
  /app/.venv/bin/python -m scripts.seed 
  
fi

echo "Starting API..."

exec /app/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000