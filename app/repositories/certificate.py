from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.base_repository import BaseRepository
from app.models.certificate import Certificate


class CertificateRepository(BaseRepository[Certificate]):
    def __init__(self, db: AsyncSession):
        super().__init__(db, Certificate)
