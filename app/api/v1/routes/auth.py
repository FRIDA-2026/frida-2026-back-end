from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.schemas.auth.response import TokenResponse
from app.schemas.auth.request import LoginRequest

router = APIRouter()

#TO DO
@router.post("/login", summary="#TODO - Login")
async def login(db: AsyncSession = Depends(get_db)):
    return {""}