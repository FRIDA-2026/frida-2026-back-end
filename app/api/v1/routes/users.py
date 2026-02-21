from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.schemas.user.response import UserResponse
from app.schemas.user.request import UserCreate
from app.core.query_params import QueryParams
from app.schemas.pagination import PaginatedResponse
from app.services.user import UserService
from app.repositories.user import UserRepository

router = APIRouter()

#TO DO
@router.get("/{user_id}", summary="# TODO - Get User")
async def get_user(user_id: int, db: AsyncSession = Depends(get_db)):
    return {"id": user_id}

#TO DO
@router.get("/", response_model=PaginatedResponse[UserResponse], summary="# TODO - list users with filters and pagination")
async def list_users(
    params: QueryParams = Depends(),
    db: AsyncSession = Depends(get_db)
):
    repository = UserRepository(db)
    service = UserService(repository)
    total, users = await service.list_users(params, params.filters)

    return PaginatedResponse(
        total=total,
        limit=params.limit,
        offset=params.offset,
        items=users
    )