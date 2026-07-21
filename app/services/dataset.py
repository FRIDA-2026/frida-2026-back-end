import logging
import os
import uuid
import asyncio
import anyio
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from app.repositories.dataset import DatasetRepository
from app.repositories.background_task import BackgroundTaskRepository
from app.models.dataset import Dataset, Owner, DatasetStatus
from app.models.user import User, UserRole

from app.models.audit_log import AuditLog, AuditAction

from app.schemas.dataset.response import DatasetGetResponse
from app.schemas.pagination import QueryOptions, PaginatedResponse
from app.schemas.common import GenericMessage
from app.core.exceptions import (
    DatasetValidationException,
    EntityNotFoundException,
    InternalServerException,
    AuthenticationException
)
from app.core.config import settings
from app.core.security import verify_password
from app.core.orcid import validate_orcid_exists
from app.tasks.certificate import issue_deletion_certificate


logger = logging.getLogger(__name__)


class FileAsyncReader(Protocol):
    async def read(self, size:int) -> bytes: ...

class DatasetService:
    def __init__(self, repository: DatasetRepository, task_repository: BackgroundTaskRepository ):
        self.repository = repository
        self.task_repository = task_repository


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
            status=DatasetStatus.METADATA_ONLY,  # Initial status: only metadata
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

        if not db_dataset or db_dataset.is_deleted or (user.role != UserRole.ADMIN and db_dataset.uploaded_by_user_id != user.id):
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

        if dataset.uploaded_by_user_id != user.id:
            raise AuthenticationException("Not authorized to delete this dataset.")

        if not verify_password(password, user.hashed_password):
            raise AuthenticationException("Incorrect password.")

        # collect related files for deletion after the dataset is hard-deleted
        image_to_delete = None
        if dataset.image_url:
            image_to_delete = str(settings.UPLOAD_DIR / dataset.image_url.split("/")[-1])

        dataset_file_to_delete = None
        if dataset.file_path:
            dataset_file_to_delete = str(dataset.file_path)

        # The deletion certificate attests a dataset that will no longer exist, so
        # what it records has to be read while the row is still here.
        certificate_subject = {
            "dataset_id": dataset.id,
            "dataset_name": dataset.title,
            "owner_user_id": dataset.uploaded_by_user_id,
        }

        # prepare audit log entry before deletion
        audit_log = AuditLog(
            action=AuditAction.DATASET_HARD_DELETE,
            user_id=user.id,
            target_id=dataset.id,
            target_name=dataset.title,
            details={
                "deleted_by_role": user.role.value,
                "dataset_status_before_delete": dataset.status,
                "had_file": bool(dataset.file_path)
            }
        )

        try:
            # Hard Delete
            await self.repository.db.delete(dataset)
            self.repository.db.add(audit_log)
            await self.repository.db.commit()

        except Exception as e:
            await self.repository.db.rollback()
            logger.error(f"Critical Database Error during hard deletion of dataset {dataset_id}: {e}")
            raise InternalServerException("Hard Deletion failed.")

        # The instant the dataset stopped existing, captured here rather than where
        # the certificate is issued: removing a multi-gigabyte file can take
        # seconds.
        deleted_at = datetime.now(timezone.utc)

        # Cleanup failures are non-critical after commit and should not fail the request.
        if image_to_delete:
            try:
                await self._remove_file(image_to_delete)
            except Exception as e:
                logger.warning(
                    f"Dataset {dataset_id} deleted from DB, but failed to remove image file '{image_to_delete}': {e}"
                )

        if dataset_file_to_delete:
            try:
                await self._remove_file(dataset_file_to_delete)
            except Exception as e:
                logger.warning(
                    f"Dataset {dataset_id} deleted from DB, but failed to remove dataset file '{dataset_file_to_delete}': {e}"
                )

        # Issued last, once the row and the files are all gone, so the certificate
        # attests a deletion that has fully happened rather than one still in
        # progress. issue_deletion_certificate never raises, and the try/except
        # keeps that contract from becoming the single thing standing between a
        # certificate bug and a 500 on a deletion that already succeeded.
        try:
            await issue_deletion_certificate(
                self.repository.db,
                deletion_timestamp=deleted_at,
                **certificate_subject,
            )
        except Exception as e:
            logger.error(
                f"Dataset {dataset_id} deleted from DB, but the deletion certificate failed: {e}",
                exc_info=True,
            )

        return GenericMessage(message="Dataset and all associated files have been permanently deleted.")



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
        
        # Sanitize title to create a safe filename
        safe_title = re.sub(r"[^a-zA-Z0-9_-]", "_", dataset.title)
        filename = f"{safe_title}_{dataset_id}.csv"
        return str(file_path), filename

    async def preview_dataset(self, dataset_id: int, user: User) -> dict:
        """
        Returns a preview of the processed dataset: first 5 rows and
        per-column statistics.
        """
        dataset = await self.get_dataset(dataset_id, user)

        if not dataset.file_path:
            raise DatasetValidationException(
                "This dataset has not been processed yet."
            )

        file_path = Path(dataset.file_path)
        if not file_path.exists():
            raise DatasetValidationException(
                "The dataset file is no longer available."
            )

        import polars as pl

        fp = str(file_path)

        # Fast: read only first 5 rows for the preview table
        preview_df = pl.read_csv(fp, n_rows=5, infer_schema=True)
        preview_rows = preview_df.to_dicts()
        columns_order = preview_df.columns
        total_columns = len(columns_order)

        # Single lazy scan computes all column stats in one pass.
        # Per-column .collect() would re-scan the file N times.
        lazy = pl.scan_csv(fp, infer_schema=True)

        all_aggs = [pl.len().alias("__total_rows")]
        for col_name in columns_order:
            col = pl.col(col_name)
            dtype_str = str(preview_df[col_name].dtype)
            is_numeric = dtype_str in ("Int64", "Float64", "Int32", "Float32")

            all_aggs += [
                col.n_unique().alias(f"{col_name}__unique"),
                col.null_count().alias(f"{col_name}__null_count"),
            ]
            if is_numeric:
                all_aggs += [
                    col.min().alias(f"{col_name}__min"),
                    col.max().alias(f"{col_name}__max"),
                    col.mean().alias(f"{col_name}__mean"),
                ]

        stats_row = lazy.select(all_aggs).collect().row(0, named=True)
        total_rows = stats_row["__total_rows"]

        columns_stats = []
        for col_name in columns_order:
            dtype_str = str(preview_df[col_name].dtype)
            is_numeric = dtype_str in ("Int64", "Float64", "Int32", "Float32")

            count = total_rows - stats_row[f"{col_name}__null_count"]

            columns_stats.append({
                "name": col_name,
                "dtype": "numeric" if is_numeric else "categorical",
                "count": count,
                "unique": stats_row[f"{col_name}__unique"],
                "null_count": stats_row[f"{col_name}__null_count"],
                "top_values": [],
                "min_value": float(stats_row[f"{col_name}__min"]) if is_numeric and stats_row[f"{col_name}__min"] is not None else None,
                "max_value": float(stats_row[f"{col_name}__max"]) if is_numeric and stats_row[f"{col_name}__max"] is not None else None,
                "mean": float(stats_row[f"{col_name}__mean"]) if is_numeric and stats_row[f"{col_name}__mean"] is not None else None,
            })

        return {
            "total_rows": total_rows,
            "total_columns": total_columns,
            "preview_rows": preview_rows,
            "columns": columns_stats,
        }