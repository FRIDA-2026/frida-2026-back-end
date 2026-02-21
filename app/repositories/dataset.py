from sqlalchemy.ext.asyncio import AsyncSession
from .baseRepository import BaseRepository
from app.models.dataset import Dataset

class DatasetRepository(BaseRepository[Dataset]):

    filterable_fields = ["id", "email", "is_active"]
    sortable_fields = ["id", "email", "created_at"]

    def __init__(self, db: AsyncSession):
        super().__init__(db, Dataset) 