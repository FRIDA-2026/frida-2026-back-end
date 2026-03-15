from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from sqlalchemy import select

from .base_repository import BaseRepository
from app.models.dataset import Dataset

class DatasetRepository(BaseRepository[Dataset]):

    filterable_fields = ["title", "keywords_number", "owners_number"]
    sortable_fields = ["title", "created_at"]

    def __init__(self, db: AsyncSession):
        super().__init__(db, Dataset) 

    async def save(self, db_obj: Dataset) -> Dataset:
        """
        Persist a Dataset object instance with its related  owners to the database.
        """
        self.db.add(db_obj)
        await self.db.flush()
        return db_obj
    
    async def get_by_id(self, id):
        """
        Override the base get_by_id to include Eager loading of related owners.
        """
        query = (
            select(Dataset)
            .options(joinedload(Dataset.owners))
            .where(Dataset.id == id)
        )
        result = await self.db.execute(query)
        return result.scalars().first()