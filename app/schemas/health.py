from typing import Any

from pydantic import BaseModel


class HealthStatusResponse(BaseModel):
    status: str


class ComponentHealthResponse(BaseModel):
    """Single-component health probe (database / redis)."""

    database: str | None = None
    redis: str | None = None


class ProtectedHealthResponse(BaseModel):
    status: str
    user_subject: Any | None = None
