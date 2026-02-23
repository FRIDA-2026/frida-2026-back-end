from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.repositories.user import UserRepository
from app.services.dataset import DatasetService


def get_dataset_service(db: AsyncSession = Depends(get_db),
) -> DatasetService:
    repository = UserRepository(db)
    return DatasetService(repository)