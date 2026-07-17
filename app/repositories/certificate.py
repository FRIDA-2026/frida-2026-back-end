from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.base_repository import BaseRepository
from app.models.certificate import Certificate
from app.models.dataset import Dataset


class CertificateRepository(BaseRepository[Certificate]):
    def __init__(self, db: AsyncSession):
        super().__init__(db, Certificate)

    async def get_dataset_including_deleted(self, dataset_id: int) -> Optional[Dataset]:
        """
        Retrieve the dataset a certificate attests, soft-deleted or not.

        Deliberately skips the ``is_deleted`` filter DatasetRepository applies: an
        anonymization that finished is a fact worth certifying even if the dataset
        was deleted while it ran, and the certificate outlives it either way
        (dataset_id is ON DELETE SET NULL).
        """
        return await self.db.get(Dataset, dataset_id)
