import logging
import os
import uuid
import asyncio
import anyio
from pathlib import Path

from app.repositories.dataset import DatasetRepository
from app.models.dataset import Dataset, Owner
from app.models.user import User, UserRole
from app.core.exceptions import (
    DatasetValidationException,
    EntityNotFoundException,
    InternalServerException,
    AuthenticationException
)
from app.core.config import settings
from app.schemas.pagination import QueryOptions
from app.schemas.pagination import PaginatedResponse
from app.schemas.dataset.response import DatasetGetResponse, DatasetUploadedResponse
from app.schemas.dataset.request import DatasetUpdate
from app.schemas.common import GenericMessage
from app.core.security import verify_password
from app.core.orcid import validate_orcid_exists
from app.core.celery_app import celery_app


logger = logging.getLogger(__name__)


class DatasetService:
    def __init__(self, repository: DatasetRepository):
        self.repository = repository


    async def _validate_all_orcids(self, owners):
        orcids_to_validate = list(set(owner.orcid_id for owner in owners if owner.orcid_id))
        if not orcids_to_validate: 
            return
        
        tasks = [validate_orcid_exists(oid) for oid in orcids_to_validate]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for i, result in enumerate(results):
            if isinstance(result, Exception): 
                raise result

            if result is False:
                raise DatasetValidationException(f"The ORCID '{orcids_to_validate[i]}' is invalid.")


    async def _write_file(self, path: str, content: bytes):
        """Helper to write files in a threadpool to avoid blocking."""
        file_path = Path(path)
        file_path.parent.mkdir(parents=True, exist_ok=True)

        def sync_write():
            with open(path, "wb") as f:
                f.write(content)
        await anyio.to_thread.run_sync(sync_write)
        
    
    async def _remove_file(self, path: str):
        """Helper to remove files in a threadpool to avoid blocking."""
        if not path:
            return
        
        def sync_remove():
            if os.path.exists(path):
                os.remove(path)
        await anyio.to_thread.run_sync(sync_remove)


    async def create_dataset(self, user_id: int, dataset_in) -> Dataset:
        # ORCID validation
        await self._validate_all_orcids(dataset_in.owners)

        db_dataset = Dataset(
            **dataset_in.model_dump(exclude={"owners"}),
            uploaded_by_user_id=user_id,
            is_deleted=False,
            image_url=None, # will be filled in the image upload endpoint
        )

        # Add owners to the dataset
        for owner_schema in dataset_in.owners:
            owner_obj = None

            # If ORCID ID is provided, try to find existing owner
            if owner_schema.orcid_id:
                owner_obj = await self.repository.get_owner_by_orcid(owner_schema.orcid_id)

            if not owner_obj:
                owner_obj = Owner(**owner_schema.model_dump())
            else:
                owner_obj.first_name = owner_schema.first_name
                owner_obj.last_name = owner_schema.last_name
            
            db_dataset.owners.append(owner_obj)
            
        db_dataset.owners_number = len(db_dataset.owners)

        try:
            await self.repository.save(db_dataset)
            await self.repository.db.commit()
            return await self.repository.get_by_id(db_dataset.id)
        except Exception as e:
            await self.repository.db.rollback()
            logger.error(f"Critical Database Error during creation: {e}")
            raise InternalServerException("Could not create dataset. Please try again later.")
        

    async def upload_dataset_image(self, dataset_id: int, user: User, content: bytes, extension: str) -> str:
        dataset = await self.get_dataset(dataset_id, user)

        file_name = f"{uuid.uuid4()}{extension}"
        upload_path = settings.UPLOAD_DIR / "datasets"
        upload_path.mkdir(parents=True, exist_ok=True)

        full_path = str(upload_path / file_name)
        await self._write_file(full_path, content)

        image_url = f"/static/uploads/datasets/{file_name}"
        dataset.image_url = image_url

        await self.repository.save(dataset)
        await self.repository.db.commit()
        return image_url
    

    async def process_csv_upload(self, dataset_id: int, user: User, file_content: bytes, filename: str):
        await self.get_dataset(dataset_id, user)

        file_size_mb = len(file_content) / (1024 * 1024)
        temp_path = settings.TEMP_DIR / f"{uuid.uuid4()}_{filename}"
        await self._write_file(str(temp_path), file_content)

        # Queue Segregation
        queue_name = "small_datasets" if file_size_mb < 50 else "large_datasets"
        routing_key = "dataset.small" if file_size_mb < 50 else "dataset.large"

        task = celery_app.send_task(
            "app.tasks.dataset.process_csv",
            args=[dataset_id, str(temp_path)],
            queue=queue_name,
            routing_key=routing_key
        )

        return DatasetUploadedResponse(
            status="processing",
            task_id=task.id,
            message=f"File uploaded to {queue_name} queue."
        )


    async def get_dataset(self, dataset_id: int, current_user: User) -> Dataset:
        dataset = await self.repository.get_by_id(dataset_id)
        if not dataset or dataset.is_deleted:
            raise EntityNotFoundException("Dataset")
        
        if current_user.role != UserRole.ADMIN and dataset.uploaded_by_user_id != current_user.id:
            raise EntityNotFoundException("Dataset")
        
        return dataset


    async def list_datasets(self, options: QueryOptions, current_user: User) -> PaginatedResponse[DatasetGetResponse]:
        if current_user.role != UserRole.ADMIN:
            options.filters["uploaded_by_user_id"] = str(current_user.id)

        total, items = await self.repository.list(options)

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=items
        )


    async def update_dataset(self, user: User, dataset_id: int, dataset_in: DatasetUpdate) -> Dataset:
        db_dataset = await self.repository.get_by_id(dataset_id)

        if not db_dataset or (user.role != UserRole.ADMIN and db_dataset.uploaded_by_user_id != user.id):
            raise EntityNotFoundException("Dataset")
        
        await self._validate_all_orcids(dataset_in.owners)

        old_image_path = None
        new_file_name = None
        image_url = db_dataset.image_url

        if dataset_in.image_content and dataset_in.image_extension:
            new_file_name = f"{uuid.uuid4()}{dataset_in.image_extension}"
            if db_dataset.image_url:
                old_image_path = str(settings.UPLOAD_DIR / db_dataset.image_url.split("/")[-1])

            try:
                full_path = str(settings.UPLOAD_DIR / new_file_name)
                await self._write_file(full_path, dataset_in.image_content)
                image_url = f"/static/uploads/datasets/{new_file_name}"
            except Exception as e:
                logger.error(f"Failed to save image: {e}")
                raise InternalServerException("Could not save the image.")
        
        try:
            db_dataset.title = dataset_in.title
            db_dataset.abstract = dataset_in.abstract
            db_dataset.description = dataset_in.description
            db_dataset.keywords = dataset_in.keywords
            db_dataset.image_url = image_url

            new_owners = []
            for owner_schema in dataset_in.owners:
                owner_obj = None
                if owner_schema.orcid_id:
                    owner_obj = await self.repository.get_owner_by_orcid(owner_schema.orcid_id)

                if not owner_obj:
                    owner_obj = Owner(**owner_schema.model_dump())
                else:
                    owner_obj.first_name = owner_schema.first_name
                    owner_obj.last_name = owner_schema.last_name
                new_owners.append(owner_obj)
            
            db_dataset.owners = new_owners
            db_dataset.owners_number = len(new_owners)

            await self.repository.save(db_dataset)
            await self.repository.db.commit()

            if old_image_path:
                await self._remove_file(old_image_path)
            
            return await self.repository.get_by_id(db_dataset.id)
        
        except Exception as e:
            await self.repository.db.rollback()
            if new_file_name:
                await self._remove_file(str(settings.UPLOAD_DIR / new_file_name))
            logger.error(f"Critical Database Error during update: {e}")
            raise InternalServerException("Update failed.")

    async def delete_dataset(
        self,
        user: User,
        dataset_id: int,
        password: str,
    ) -> GenericMessage:
        
        dataset = await self.repository.get_by_id(dataset_id)
        if not dataset or dataset.is_deleted:
            raise EntityNotFoundException("Dataset")
        
        if user.role != UserRole.ADMIN and dataset.uploaded_by_user_id != user.id:
            raise AuthenticationException("Not authorized to delete this dataset.")
        
        if not verify_password(password, user.hashed_password):
            raise AuthenticationException("Incorrect password.")
        
        image_to_delete = None
        if dataset.image_url:
            image_to_delete = str(settings.UPLOAD_DIR / dataset.image_url.split("/")[-1])
        
        try:
            dataset.is_deleted = True
            dataset.image_url = None
            
            await self.repository.save(dataset)
            await self.repository.db.commit()

            if image_to_delete:
                await self._remove_file(image_to_delete)

            return GenericMessage(message="Dataset has been disabled successfully.")

        except Exception as e:
            await self.repository.db.rollback()
            logger.error(f"Critical Database Error during deletion: {e}")
            raise InternalServerException("Deletion failed.")
        