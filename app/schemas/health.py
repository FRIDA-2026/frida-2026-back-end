from pydantic import BaseModel


class HealthStatusResponse(BaseModel):
    status: str


class DatabaseHealthResponse(BaseModel):
    """Single-component health probe for the database."""

    database: str


class RedisHealthResponse(BaseModel):
    """Single-component health probe for redis."""

    redis: str


class ProtectedHealthResponse(BaseModel):
    status: str
    user_subject: str | None = None
