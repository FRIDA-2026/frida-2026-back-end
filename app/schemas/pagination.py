from typing import Generic, TypeVar, List
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any, Literal

T = TypeVar("T")

class QueryOptions(BaseModel):
    limit: int = Field(10, ge=1, le=100)
    offset: int = Field(0, ge=0, le=2000)
    sort_by: Optional[str] = None
    order: Literal["asc", "desc"] = "asc"
    filters: Dict[str, Any] = Field(default_factory=dict, json_schema_extra={"include_in_schema": False})

class PaginatedResponse(BaseModel, Generic[T]):
    total: int
    limit: int
    offset: int
    items: List[T]