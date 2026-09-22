from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.dependencies.auth import get_current_user
from app.core.database import get_db
from app.core.redis import redis_client
from app.schemas.health import (
    DatabaseHealthResponse,
    HealthStatusResponse,
    ProtectedHealthResponse,
    RedisHealthResponse,
)

router = APIRouter()


@router.get("/ping", response_model=HealthStatusResponse)
async def ping():
    return HealthStatusResponse(status="ok")


@router.get("/db", response_model=DatabaseHealthResponse)
async def db_health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return DatabaseHealthResponse(database="ok")


@router.get("/redis", response_model=RedisHealthResponse)
async def redis_health():
    redis = await redis_client.get_client()
    await redis.ping()
    return RedisHealthResponse(redis="ok")


@router.get("/protected-health", response_model=ProtectedHealthResponse)
async def check_auth_health(current_user: str = Depends(get_current_user)):
    """
    This route is used to test the requirement of a valid
    JWT 'Authorization: Bearer <token>' header.
    """
    return ProtectedHealthResponse(status="ok", user_subject=current_user)
