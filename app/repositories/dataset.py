from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from sqlalchemy import select, func
from typing import Optional, Tuple, List

from .base_repository import BaseRepository
from app.models.dataset import Dataset, Owner
from app.schemas.pagination import QueryOptions

class DatasetRepository(BaseRepository[Dataset]):

    filterable_fields = ["title", "keywords_number", "owners_number", "uploaded_by_user_id", "status"]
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
    
    async def get_by_id(self, id) -> Optional[Dataset]:
        """
        Override the base get_by_id to include Eager loading of related owners.
        """
        query = (
            select(Dataset)
            .options(
                joinedload(Dataset.owners),
                joinedload(Dataset.uploaded_by)
            )
            .where(Dataset.id == id)
            .where(Dataset.is_deleted == False)
        )
        result = await self.db.execute(query)
        return result.scalars().first()
    
    async def list(self, options: QueryOptions) -> Tuple[int, List[Dataset]]:
        """
        List datasets with pagination, filtering and sorting.
        """
        base_query = select(self.model).where(self.model.is_deleted == False)
        base_query = self.apply_filters(base_query, options.filters)

        count_query = select(func.count()).select_from(base_query.subquery())
        total_result = await self.db.execute(count_query)
        total = total_result.scalar_one()

        data_query = base_query.options(
            joinedload(Dataset.owners),
            joinedload(Dataset.uploaded_by)
        )
        data_query = self.apply_sorting(data_query, options.sort_by, options.order)
        
        data_result = await self.db.execute(
            data_query.limit(options.limit).offset(options.offset)
        )
        items = data_result.scalars().unique().all()
        
        return total, items

    async def get_owner_by_orcid(self, orcid_id: str) -> Optional[Owner]:
        """
        Fetch an Owner by their ORCID ID, if it exists.
        """
        query = select(Owner).where(Owner.orcid_id == orcid_id)
        result = await self.db.execute(query)
        return result.scalars().first()


    async def get_datasets_by_ids(self, dataset_ids: List[int]) -> List[Dataset]:
        """
        Batch-fetch datasets by a list of IDs to prevent N+1 queries.
        Only fetches the needed columns for in-memory grouping (avoids heavy eager loads).
        """
        if not dataset_ids:
            return []
            
        query = select(Dataset).where(Dataset.id.in_(dataset_ids))
        result = await self.db.execute(query)
        return list(result.scalars().all())
