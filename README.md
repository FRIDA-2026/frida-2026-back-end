# frida-2026-back-end
Backend service for the Frida 2026 project.

## Tech Stack

- Python
- FastAPI
- SQLAlchemy
- PostgreSQL
- Docker

## Project Structure

```
app/
 ├ api/            # API routes
 ├ core/           # configuration and security utilities
 ├ models/         # SQLAlchemy database models
 ├ repositories/   # database access layer
 ├ schemas/        # request/response validation schemas
 ├ services/       # business logic layer
```

## Requirements

Before starting, make sure you have installed:
- Docker
- Docker Compose

Check your installation:

```bash
docker --version
docker compose version
```

## How to Run the Backend
Follow the steps below carefully.

### 1. Create the Environment file:
```bash
cp .env.example .env.docker
```

### 2. Generate Secret Keys
You need to generate secure keys for:
- ACCESS_TOKEN_SECRET_KEY
- REFRESH_TOKEN_SECRET_KEY
- EMAIL_TOKEN_SECRET_KEY

Generate them using:
```bash
openssl rand -hex 32
```

Run the command three times and copy each generated value.

### 3. Configure the .env.docker file
Open .env.docker and fill in the variables
```env
ACCESS_TOKEN_SECRET_KEY=
REFRESH_TOKEN_SECRET_KEY=
EMAIL_TOKEN_SECRET_KEY=

ACCESS_TOKEN_EXPIRE_MINUTES=
REFRESH_TOKEN_EXPIRE_MINUTES=

DEBUG=False
APP_ENV=docker
RUN_SEED_DATA=False
RELOAD=False

DB=
DB_USER=
DB_PASSWORD=
DB_HOST=
DB_PORT=

MAIL_USERNAME=
MAIL_PASSWORD=
MAIL_FROM=
MAIL_PORT=587
MAIL_SERVER=
MAIL_FROM_NAME=""
MAIL_STARTTLS=True
MAIL_SSL_TLS=False
USE_CREDENTIALS=True
VALIDATE_CERTS=True

CELERY_BROKER_URL=
CELERY_RESULT_BACKEND=
REDIS_URL=

FRONTEND_URL=
```

Adjust the values according to your database and SMTP configuration.

Make sure the database credentials match the database container defined in
the  docker-compose.yaml file configuration.

### 4. Build and Run the Containers
After configuring everything, run:
```bash
docker compose up --build
```

If everything is correct, the backend should start successfully.

## API Documentation

After the application starts, open:

http://localhost:8000/docs

Interactive documentation is provided via Swagger UI.

## Stopping the Application
To stop the containers:
```bash
docker compose down
```

To remove volumes as well:
```bash
docker compose down -v
```

## Test Coverage

The project uses pytest with pytest-cov to measure test coverage.

Run tests with coverage:

```bash
pytest --cov=app --cov-report=term-missing --cov-report=html
```