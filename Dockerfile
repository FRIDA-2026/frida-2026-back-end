FROM python:3.13-slim-bookworm

RUN apt-get update && \
    apt-get install -y curl vim netcat-openbsd && \
    rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.7.9 /uv /uvx /bin/

ENV PATH="/root/.local/bin:$PATH"
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked

COPY ./app ./app
COPY migrations ./migrations
COPY alembic.ini ./

COPY scripts ./scripts
RUN chmod +x scripts/start.sh

CMD ["scripts/start.sh"]
