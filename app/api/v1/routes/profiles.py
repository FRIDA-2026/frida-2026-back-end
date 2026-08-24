from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.models.privacy_profile import PrivacyProfile
from app.schemas.privacy_profile import PrivacyProfileResponse


router = APIRouter(prefix="/profiles", tags=["Profiles"])

@router.get("", response_model=list[PrivacyProfileResponse], summary="List all privacy profiles")
async def list_profiles(db: AsyncSession = Depends(get_db)):
    """
    Retorna a lista de perfis de privacidade disponíveis no sistema.
    """
    result = await db.execute(select(PrivacyProfile).order_by(PrivacyProfile.id))
    return result.scalars().all()
