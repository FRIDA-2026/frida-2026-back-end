from fastapi import APIRouter

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.api.v1.dependencies.services import PrivacyProfileServiceDep
from app.schemas.pagination import PaginatedResponse
from app.schemas.privacy_profile import PrivacyProfileResponse

router = APIRouter()


@router.get("/", response_model=PaginatedResponse[PrivacyProfileResponse], summary="List privacy profiles")
async def list_profiles(
    current_user: CurrentUser, profile_service: PrivacyProfileServiceDep, query_options: QueryParamsDep
):
    """
    Lists all privacy profiles with pagination, filtering and sorting.
    Any authenticated user can access this endpoint.
    """
    return await profile_service.list_profiles(query_options)


@router.get("/{profile_id}", response_model=PrivacyProfileResponse, summary="Get privacy profile by ID")
async def get_profile(current_user: CurrentUser, profile_id: int, profile_service: PrivacyProfileServiceDep):
    """
    Retrieves a specific privacy profile by its id.
    """
    return await profile_service.get_profile(profile_id)
