from fastapi import APIRouter

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.api.v1.dependencies.services import DatasetServiceDep
from app.schemas.dataset.response import DatasetGetResponse
from app.schemas.pagination import PaginatedResponse

router = APIRouter()


@router.get(
    "/datasets",
    response_model=PaginatedResponse[DatasetGetResponse],
    summary="List published catalog datasets",
)
async def list_catalog_datasets(
    current_user: CurrentUser,
    dataset_service: DatasetServiceDep,
    query_options: QueryParamsDep,
):
    """Lists published datasets visible to any authenticated platform user."""
    return await dataset_service.list_catalog(query_options, current_user)
