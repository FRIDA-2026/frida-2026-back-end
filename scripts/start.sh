#!/bin/sh

MAX_RETRIES=10
RETRY_COUNT=0

echo "Environment: $APP_ENV"

echo "Running migrations with retry..."

until /app/.venv/bin/alembic upgrade head ; do
  RETRY_COUNT=$((RETRY_COUNT + 1))

  if [ $RETRY_COUNT -ge $MAX_RETRIES ]; then
      echo "ERROR: Database migration failed after $MAX_RETRIES attempts. Exiting."
      exit 1
  fi
  
  echo "Database not ready yet, retrying in 2s... (attempt $RETRY_COUNT/$MAX_RETRIES)"
  sleep 2
done

echo "Migrations applied successfully"
exec "$@"

IF_SEED=$(echo "$RUN_SEED_DATA" | tr '[:upper:]' '[:lower:]')

if [ "$IF_SEED" = "true" ]; then
  echo "Running development seeds..."
  /app/.venv/bin/python -m scripts.seed 
  
fi

echo "Starting API..."

exec /app/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000