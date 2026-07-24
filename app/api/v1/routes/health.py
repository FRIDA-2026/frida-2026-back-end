from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.dependencies.auth import get_current_user
from app.core.database import get_db
from app.core.redis import redis_client

router = APIRouter()


@router.get("/ping")
async def ping():
    return {"status": "ok"}


@router.get("/db")
async def db_health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return {"database": "ok"}


@router.get("/redis")
async def redis_health():
    redis = await redis_client.get_client()
    await redis.ping()
    return {"redis": "ok"}


@router.get("/protected-health")
async def check_auth_health(current_user: str = Depends(get_current_user)):
    """
    This route is used to test the requirement of a valid
    JWT 'Authorization: Bearer <token>' header.
    """
    return {"status": "ok", "user_subject": current_user}
