import logging
import os
import uuid

from app.repositories.dataset import DatasetRepository
from app.models.dataset import Dataset, Owner
from app.models.user import User, UserRole
from app.core.exceptions import DatasetValidationException
from app.core.config import settings
from app.schemas.pagination import QueryOptions
from app.schemas.pagination import PaginatedResponse
from app.schemas.dataset.response import DatasetGetResponse


logger = logging.getLogger(__name__)


class DatasetService:
    def __init__(self, repository: DatasetRepository):
        self.repository = repository

    async def create_dataset(self, user_id: int, dataset_in) -> Dataset:
        if not dataset_in.owners:
            raise DatasetValidationException("At least one owner is required.")
        
        upload_path = settings.UPLOAD_DIR
        image_url = None
        file_name = None
        
        if dataset_in.image_content and dataset_in.image_extension:
            if dataset_in.image_extension not in [".jpg", ".jpeg", ".png"]:
                raise DatasetValidationException("Invalid image format")

            file_name = f"{uuid.uuid4()}{dataset_in.image_extension}"

            upload_path.mkdir(parents=True, exist_ok=True)
            
            try:
                with open(upload_path / file_name, "wb") as f:
                    f.write(dataset_in.image_content)
                image_url = f"/static/uploads/datasets/{file_name}"
            except Exception as e:
                logger.error(f"Failed to write file: {e}")
                raise DatasetValidationException("Could not save image.")

        db_dataset = Dataset(
            **dataset_in.model_dump(exclude={"owners", "image_content", "image_extension", "uploaded_by_user_id"}),
            image_url=image_url,
            uploaded_by_user_id=user_id,
        )

        # Add owners to the dataset
        for owner_data in dataset_in.owners:
            new_owner = Owner(**owner_data.model_dump())
            db_dataset.owners.append(new_owner)

        db_dataset.owners_number = len(db_dataset.owners)

        try:
            await self.repository.save(db_dataset)
            await self.repository.db.commit()
            # await self.repository.db.refresh(db_dataset)
            return db_dataset
        except Exception as e:
            await self.repository.db.rollback()
            if file_name:
                file_path = upload_path / file_name
                if file_path.exists():
                    os.remove(file_path)
            logger.error(f"Database error: {e}")
            raise DatasetValidationException("Could not create dataset.")
        
    async def get_dataset(self, dataset_id: int) -> Dataset:
        dataset = await self.repository.get_by_id(dataset_id)
        if not dataset:
            raise DatasetValidationException("Dataset not found.")
        
        return dataset
    
    async def list_datasets(self, options: QueryOptions, current_user: User) -> PaginatedResponse[DatasetGetResponse]:
        # Visibility restriction: Non-admin users can only see their own datasets
        if current_user.role != UserRole.ADMIN:
            options.filters["uploaded_by_user_id"] = str(current_user.id)

        total, items = await self.repository.list(options)

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=items
        )