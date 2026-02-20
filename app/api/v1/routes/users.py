from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.schemas.user.response import UserResponse
from app.schemas.user.request import UserCreate,UserUpdate

router = APIRouter()

#TO DO
@router.get("/{user_id}", summary="# TODO - Get User")
async def get_user(user_id: int, db: AsyncSession = Depends(get_db)):
    return {"id": user_id}