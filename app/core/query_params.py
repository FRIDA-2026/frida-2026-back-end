from fastapi import Query, Request
from typing import Optional, Literal, Dict, Any


class QueryParams:
    def __init__(
        self,
        request: Request,
        limit: int = Query(10, ge=1, le=100),
        offset: int = Query(0, ge=0, le=2000),
        sort_by: Optional[str] = Query(None),
        order: Literal["asc", "desc"] = Query("asc"),
    ):
        self.limit = limit
        self.offset = offset
        self.sort_by = sort_by
        self.order = order

        excluded = {"limit", "offset", "sort_by", "order"}

        self.filters: Dict[str, Any] = {
            key: value
            for key, value in request.query_params.items()
            if key not in excluded
        }