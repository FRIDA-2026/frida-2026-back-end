import logging
import os
import uuid
import asyncio
import anyio
from pathlib import Path
from typing import Protocol

from app.repositories.dataset import DatasetRepository
from app.models.dataset import Dataset, Owner, DatasetStatus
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
from app.schemas.common import GenericMessage
from app.core.security import verify_password
from app.core.orcid import validate_orcid_exists
from app.core.celery_app import celery_app


logger = logging.getLogger(__name__)


class FileAsyncReader(Protocol):
    async def read(self, size:int) -> bytes: ...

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


    async def _save_file_async(self, path: Path, content: bytes):
        """Helper to save files."""
        path.parent.mkdir(parents=True, exist_ok=True)
        async with await anyio.open_file(str(path), "wb") as f:
            await f.write(content)
        
    
    async def _remove_file(self, path: str):
        """Helper to remove files in a threadpool to avoid blocking."""
        if not path:
            return
        
        def sync_remove():
            if os.path.exists(path):
                os.remove(path)
        await anyio.to_thread.run_sync(sync_remove)


    async def create_dataset(self, user_id: int, dataset_in) -> Dataset:
        """Create a new dataset with owners and persist to database."""
        # ORCID validation
        await self._validate_all_orcids(dataset_in.owners)

        db_dataset = Dataset(
            **dataset_in.model_dump(exclude={"owners"}),
            uploaded_by_user_id=user_id,
            is_deleted=False,
            status=DatasetStatus.METADATA_ONLY.value,  # Initial status: only metadata
            keywords_number=len(dataset_in.keywords),
            image_url=None, # will be filled in the image upload endpoint
            file_path=None,  # will be filled during CSV upload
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
            await self.repository.db.flush()  # Generate ID without committing
            dataset_id = db_dataset.id  # Capture ID
            await self.repository.db.commit()

            created_dataset = await self.repository.get_by_id(dataset_id)
            if created_dataset is None:
                logger.error(f"Dataset with ID {dataset_id} was created but could not be reloaded.")
                raise InternalServerException("Could not create dataset. Please try again later.")
            return created_dataset
        
        except Exception as e:
            await self.repository.db.rollback()
            logger.error(f"Critical Database Error during creation: {e}")
            raise InternalServerException("Could not create dataset. Please try again later.")
        

    async def upload_dataset_image(self, dataset_id: int, user: User, content: bytes, extension: str) -> str:
        dataset = await self.get_dataset_for_update(dataset_id, user)

        file_name = f"{uuid.uuid4()}{extension}"
        upload_path = settings.UPLOAD_DIR
        upload_path.mkdir(parents=True, exist_ok=True)

        full_path = (upload_path / file_name)
        
        try:
            await self._save_file_async(full_path, content)

            image_url = f"/static/uploads/datasets/{file_name}"
            dataset.image_url = image_url

            await self.repository.save(dataset)
            await self.repository.db.commit()
            
            logger.info(f"Dataset {dataset_id} image uploaded successfully")
            return image_url
        except Exception as e:
            await self.repository.db.rollback()
            await self._remove_file(str(full_path))
            logger.error(f"Failed to upload dataset image: {e}")
            raise InternalServerException("Could not upload the image.")
    

    def _get_queue_config(self, file_size_mb: float) -> tuple[str, str]:
        """Determine queue name and routing key based on file size."""
        is_large = file_size_mb >= 50
        queue = "large_datasets" if is_large else "small_datasets"
        routing_key = "dataset.large" if is_large else "dataset.small"
        return queue, routing_key

    async def process_csv_upload(self, dataset_id: int, user: User, file_reader: FileAsyncReader, filename: str):
        """Upload and enqueue a CSV file for processing."""
        dataset = await self.get_dataset_for_update(dataset_id, user)

        temp_path = settings.TEMP_DIR / f"{uuid.uuid4()}_{filename}"
        temp_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Writing file in disk in chunks to avoid memory issues
        file_size_bytes = 0
        async with await anyio.open_file(str(temp_path), "wb") as f:
            while True:
                chunk = await file_reader.read(1024 * 1024) # Read in 1MB chunks
                if not chunk:
                    break
                await f.write(chunk)
                file_size_bytes += len(chunk)
        
        file_size_mb = file_size_bytes / (1024 * 1024)
        queue_name, routing_key = self._get_queue_config(file_size_mb)

        logger.info(
            f"Enqueuing dataset {dataset_id}: {file_size_mb:.2f}MB to {queue_name}"
        )

        # Enqueue task before persisting to database
        # If broker is unavailable, we fail before commit and avoid orphaned file_path
        try:
            task = celery_app.send_task(
                "app.tasks.dataset.process_csv",
                args=[dataset_id, str(temp_path)],
                queue=queue_name,
                routing_key=routing_key
            )
            logger.info(f"Dataset {dataset_id} task enqueued with ID: {task.id}")
        except Exception as e:
            # Clean up file if task enqueue failed
            await self._remove_file(str(temp_path))
            logger.error(f"Failed to enqueue dataset {dataset_id}: {e}")
            raise InternalServerException("Could not enqueue file processing. Please try again later.")

        # persist file_path and status to database after successful task enqueue
        dataset.file_path = str(temp_path)
        dataset.status = DatasetStatus.PROCESSING.value  # Change status to PROCESSING
        await self.repository.save(dataset)
        await self.repository.db.commit()

        return DatasetUploadedResponse(
            status="processing",
            task_id=task.id,
            message=f"File uploaded to {queue_name} queue. Size: {file_size_mb:.2f}MB"
        )

    async def get_dataset(self, dataset_id: int, current_user: User) -> Dataset:
        """Fetch dataset for read-only operations. Any authenticated user can view any dataset."""
        dataset = await self.repository.get_by_id(dataset_id)
        if not dataset or dataset.is_deleted:
            raise EntityNotFoundException("Dataset")
        return dataset

    async def get_dataset_for_update(self, dataset_id: int, user: User) -> Dataset:
        """Fetch dataset for write operations. Only owner or admin can modify."""
        dataset = await self.get_dataset(dataset_id, user)
        if user.role != UserRole.ADMIN and dataset.uploaded_by_user_id != user.id:
            raise AuthenticationException("Not authorized to modify this dataset.")
        return dataset


    async def list_datasets(self, options: QueryOptions, current_user: User) -> PaginatedResponse[DatasetGetResponse]:
        # All authenticated users can see all datasets
        total, items = await self.repository.list(options)

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=items
        )

    async def list_my_datasets(self, options: QueryOptions, current_user: User) -> PaginatedResponse[DatasetGetResponse]:
        # Filter to show only datasets uploaded by the current user
        options.filters["uploaded_by_user_id"] = str(current_user.id)
        total, items = await self.repository.list(options)

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=items
        )


    async def update_dataset(self, user: User, dataset_id: int, dataset_in) -> Dataset:
        """Update dataset data (title, abstract, description, keywords, owners)."""
        db_dataset = await self.repository.get_by_id(dataset_id)

        if not db_dataset or (user.role != UserRole.ADMIN and db_dataset.uploaded_by_user_id != user.id):
            raise EntityNotFoundException("Dataset")
        
        await self._validate_all_orcids(dataset_in.owners)

        try:
            db_dataset.title = dataset_in.title
            db_dataset.abstract = dataset_in.abstract
            db_dataset.description = dataset_in.description
            db_dataset.keywords = dataset_in.keywords
            db_dataset.keywords_number = len(dataset_in.keywords)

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
            
            logger.info(f"Dataset {dataset_id} data updated successfully")
            return db_dataset
        
        except Exception as e:
            await self.repository.db.rollback()
            logger.error(f"Critical Database Error during dataset update: {e}")
            raise InternalServerException("Could not update dataset. Please try again later.")

    async def update_dataset_image(self, dataset_id: int, user: User, content: bytes, extension: str) -> str:
        """Update or replace the image of an existing dataset."""
        dataset = await self.get_dataset_for_update(dataset_id, user)

        old_image_path = None
        if dataset.image_url:
            old_image_path = str(settings.UPLOAD_DIR / dataset.image_url.split("/")[-1])

        file_name = f"{uuid.uuid4()}{extension}"
        upload_path = settings.UPLOAD_DIR
        upload_path.mkdir(parents=True, exist_ok=True)

        full_path = upload_path / file_name
        
        try:
            await self._save_file_async(full_path, content)
            image_url = f"/static/uploads/datasets/{file_name}"
            dataset.image_url = image_url

            await self.repository.save(dataset)
            await self.repository.db.commit()
            
            logger.info(f"Dataset {dataset_id} image updated successfully")

            if old_image_path:
                await self._remove_file(old_image_path)
            
            return image_url
        except Exception as e:
            await self.repository.db.rollback()
            await self._remove_file(str(full_path))
            logger.error(f"Failed to update dataset image: {e}")
            raise InternalServerException("Could not update the image.")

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


    async def download_dataset(self, dataset_id: int, user: User) -> tuple[str, str]:
        """
        Prepare a dataset file for download.
        Returns a tuple of (file_path, filename).
        
        Users can only download datasets that have been processed (file_path is set).
        Any authenticated user can download any dataset.
        """
        dataset = await self.get_dataset(dataset_id, user)
        
        if not dataset.file_path:
            raise DatasetValidationException(
                "This dataset has not been processed yet. Please wait for processing to complete."
            )
        
        file_path = Path(dataset.file_path)
        
        if not file_path.exists():
            logger.error(f"Dataset file not found at {file_path} for dataset {dataset_id}")
            raise DatasetValidationException(
                "The dataset file is no longer available. It may have been deleted or corrupted."
            )
        
        try:
            # Generate a descriptive filename
            filename = f"{dataset.title.replace(' ', '_')}.csv"
            return str(file_path), filename
        except Exception as e:
            logger.error(f"Failed to prepare dataset file {file_path}: {e}")
            raise InternalServerException("Could not prepare dataset file for download.")
        