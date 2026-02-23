from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.repositories.dataset import DatasetRepository
from app.services.dataset import DatasetService


def get_dataset_service(db: AsyncSession = Depends(get_db),
) -> DatasetService:
    repository = DatasetRepository(db)
    return DatasetService(repository)