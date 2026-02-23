from fastapi import APIRouter, Depends
from app.schemas.user.response import UserResponse
from app.schemas.user.request import UserCreate
from app.api.v1.dependencies.query_params import QueryOptions, get_query_options
from app.schemas.pagination import PaginatedResponse
from app.services.user import UserService
from app.api.v1.dependencies.user_service import get_user_service

router = APIRouter()

#TO DO
@router.get("/{user_id}", summary="# TODO - Get User")
async def get_user(user_id: int, service: UserService = Depends(get_user_service)):
    return {"id": user_id}

#TO DO
@router.get("/", response_model=PaginatedResponse[UserResponse], summary="# TODO - list users with filters and pagination")
async def list_users(
    query: QueryOptions = Depends(get_query_options),
    service: UserService = Depends(get_user_service),
):
    
    return await service.list_users(query)