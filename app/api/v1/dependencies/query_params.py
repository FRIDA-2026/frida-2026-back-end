from typing import Annotated, Dict, Any
from fastapi import Request, Query, Depends
from app.schemas.pagination import QueryOptions

async def get_query_options(
    request: Request,
    options: Annotated[QueryOptions, Query()]
) -> QueryOptions:
    
    excluded = {"limit", "offset", "sort_by", "order", "filters"}
    filters: Dict[str, Any] = {}

    for key, value in request.query_params.multi_items():
        if key in excluded:
            continue

        if key in filters:
            if isinstance(filters[key], list):
                filters[key].append(value)
            else:
                filters[key] = [filters[key], value]
        else:
            filters[key] = value

    options.filters = filters
    return options

QueryParamsDep = Annotated[QueryOptions, Depends(get_query_options)]