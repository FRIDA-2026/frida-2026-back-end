# frida-2026-back-end
Backend service for the Frida 2026 project.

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

Generate them using:
```bash
openssl rand -hex 32
```

Run the command twice and copy the generated values.

### 3. Configure the .env.docker file
Open .env.docker and fill in the variables
```env
ACCESS_TOKEN_SECRET_KEY=
REFRESH_TOKEN_SECRET_KEY=
DEBUG=False
APP_ENV=docker

DB=
DB_USER=
DB_PASSWORD=
DB_HOST=
DB_PORT=
```

Adjust the values according to your database setup.

### 4. Build and Run the Containers
After configuring everything, run:
```bash
docker compose up --build
```

If everything is correct, the backend should start successfully.

## Stopping the Application
To stop the containers:
```bash
docker compose down
```

To remove volumes as well:
```bash
docker compose down -v
```