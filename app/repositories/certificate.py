from typing import Optional, Tuple, List

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.base_repository import BaseRepository
from app.models.certificate import Certificate
from app.models.dataset import Dataset
from app.schemas.pagination import QueryOptions


class CertificateRepository(BaseRepository[Certificate]):

    sortable_fields = ["created_at", "execution_timestamp", "dataset_name"]
    filterable_fields = ["certificate_type", "algorithm", "dataset_name"]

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

    async def list_certificates_by_user(
        self, options: QueryOptions, user_id: int
    ) -> Tuple[int, List[Certificate]]:
        """
        List certificates owned by a specific user, with pagination and sorting.
        """

        base_query = select(Certificate).where(Certificate.owner_user_id == user_id)

        query = self.apply_filters(base_query, options.filters)

        count_query = select(func.count()).select_from(query.subquery())
        total = (await self.db.execute(count_query)).scalar_one()

        query = self.apply_sorting(query, options.sort_by, options.order)

        items = (
            (await self.db.execute(query.limit(options.limit).offset(options.offset)))
            .scalars()
            .all()
        )
        return total, list(items)

    async def get_by_id_with_dataset(
        self, certificate_id: int
    ) -> Optional[Certificate]:
        """
        Retrieve a certificate by its ID.
        """
        query = select(Certificate).where(Certificate.id == certificate_id)
        return (await self.db.execute(query)).scalars().first()

    # TODO: evaluate pagination ceiling if user certificate volume grows.
    async def list_all_certificates_by_user(
        self, options: QueryOptions, user_id: int
    ) -> List[Certificate]:
        """
        List ALL certificates owned by a specific user WITHOUT pagination.
        This is used for in-memory grouping, where pagination is applied after grouping.
        """

        base_query = (
            select(Certificate)
            .where(Certificate.owner_user_id == user_id)
            .order_by(Certificate.execution_timestamp.desc())
        )
        
        query = self.apply_filters(base_query, options.filters)

        items = (await self.db.execute(query)).scalars().all()
        return list(items)