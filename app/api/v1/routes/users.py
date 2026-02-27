from fastapi import APIRouter, Depends
from app.schemas.user.response import UserProfileResponse
from app.schemas.user.request import UserCreate
from app.api.v1.dependencies.query_params import QueryOptions, get_query_options
from app.schemas.pagination import PaginatedResponse
from app.services.user import UserService
from app.api.v1.dependencies.user_service import get_user_service
from app.api.v1.dependencies.services import UserServiceDep
from app.api.v1.dependencies.auth import CurrentUser

router = APIRouter()

@router.get("/{user_id}", response_model=UserProfileResponse, summary="Get user profile by ID")
async def get_user_profile(
    user_id: int, 
    current_user: CurrentUser, 
    user_service: UserServiceDep
):
    return await user_service.get_user_profile_by_id(user_id)

#TO DO
@router.get("/", response_model=PaginatedResponse[UserProfileResponse], summary="# TODO - list users with filters and pagination")
async def list_users(
    query: QueryOptions = Depends(get_query_options),
    service: UserService = Depends(get_user_service),
):  
    return await service.list_users(query)
