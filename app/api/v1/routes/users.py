from fastapi import APIRouter

from app.schemas.user.response import UserProfileResponse
from app.schemas.user.request import UserCreate, UserUpdate
from app.schemas.pagination import PaginatedResponse
from app.api.v1.dependencies.services import UserServiceDep
from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.api.v1.dependencies.permissions import AdminRequired

router = APIRouter()

@router.get("/{user_id}", response_model=UserProfileResponse, summary="Get user profile by ID")
async def get_user_profile(
    user_id: int, 
    current_user: CurrentUser, 
    user_service: UserServiceDep
):
    """
    Retrieve a user's profile by their id.
    """
    return await user_service.get_user_profile_by_id(user_id, current_user)


#TO DO
@router.get("/", response_model=PaginatedResponse[UserProfileResponse], summary="# TODO - list users with filters and pagination")
async def list_users(
    user_service: UserServiceDep,
    query: QueryParamsDep,
    admin_user: AdminRequired
):  
    """
    List all users. Restricted to ADMIN users only.
    """
    return await user_service.list_users(query)


@router.put("/{user_id}", response_model=UserProfileResponse, summary="Update user profile")
async def update_user_profile(
    user_id: int,
    user_data: UserUpdate,
    current_user: CurrentUser,
    user_service: UserServiceDep
):
    """
    Update a user's profile.
    """
    return await user_service.update_user(user_id, user_data, current_user)
