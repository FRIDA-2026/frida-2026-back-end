from sqlalchemy.ext.asyncio import AsyncSession

from app.models.privacy_profile import PrivacyProfile
from app.repositories.base_repository import BaseRepository


class PrivacyProfileRepository(BaseRepository[PrivacyProfile]):
    filterable_fields = ["level", "is_builtin"]
    sortable_fields = ["name", "created_at"]

    def __init__(self, db: AsyncSession):
        super().__init__(db, PrivacyProfile)
