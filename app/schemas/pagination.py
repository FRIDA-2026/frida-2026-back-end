from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class QueryOptions(BaseModel):
    limit: int = Field(10, ge=1, le=100)
    offset: int = Field(0, ge=0, le=2000)
    sort_by: str | None = None
    order: Literal["asc", "desc"] = "asc"
    filters: dict[str, Any] = Field(default_factory=dict, json_schema_extra={"include_in_schema": False})


class PaginatedResponse[T](BaseModel):
    total: int
    limit: int
    offset: int
    items: list[T]
