from typing import Optional, Tuple, List

from sqlalchemy import select, func
from sqlalchemy.orm import joinedload
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.base_repository import BaseRepository
from app.models.certificate import Certificate
from app.models.dataset import Dataset
from app.schemas.pagination import QueryOptions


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

    async def list_certificates_by_user(
        self, options: QueryOptions, user_id: int
    ) -> Tuple[int, List[Certificate]]:
        """
        List certificates owned by a specific user, with pagination and sorting.
        """

        base_query = select(Certificate).where(Certificate.owner_user_id == user_id)

        if options.filters:

            if "dataset_name" in options.filters:
                search_term = options.filters["dataset_name"]
                base_query = base_query.where(Certificate.dataset_name.ilike(f"%{search_term}%"))
            

            if "certificate_type" in options.filters:
                base_query = base_query.where(Certificate.certificate_type == options.filters["certificate_type"])
                

            if "algorithm" in options.filters:
                base_query = base_query.where(Certificate.algorithm == options.filters["algorithm"])


        count_query = select(func.count()).select_from(base_query.subquery())
        total = (await self.db.execute(count_query)).scalar_one()

        sort_field = options.sort_by or "created_at"
        order_col = getattr(Certificate, sort_field, Certificate.created_at)
        data_query = base_query.order_by(
            order_col.desc() if options.order == "desc" else order_col.asc()
        )

        items = (
            (
                await self.db.execute(
                    data_query.limit(options.limit).offset(options.offset)
                )
            )
            .scalars()
            .all()
        )
        return total, list(items)

    async def get_by_id_with_dataset(
        self, certificate_id: int
    ) -> Optional[Certificate]:
        """
        Retrieve a certificate by its ID, including the associated dataset, if any.
        """
        query = (
            select(Certificate)
            .options(joinedload(Certificate.dataset))
            .where(Certificate.id == certificate_id)
        )
        return (await self.db.execute(query)).scalars().first()
