import logging
import os
import uuid
import asyncio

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
from app.schemas.dataset.response import DatasetGetResponse
from app.schemas.dataset.request import DatasetUpdate
from app.schemas.common import GenericMessage
from app.core.security import verify_password
from app.core.orcid import validate_orcid_exists


logger = logging.getLogger(__name__)


class DatasetService:
    def __init__(self, repository: DatasetRepository):
        self.repository = repository


    async def create_dataset(self, user_id: int, dataset_in) -> Dataset:
        if not dataset_in.owners:
            raise DatasetValidationException("At least one owner is required.")
        
        for owner_data in dataset_in.owners:
            if owner_data.orcid_id:
                is_valid = await validate_orcid_exists(owner_data.orcid_id)
                if not is_valid:
                    raise DatasetValidationException(
                        f"ORCID identifier '{owner_data.orcid_id}' not found or invalid"
                    )
        
        upload_path = settings.UPLOAD_DIR
        image_url = None
        file_name = None
        
        if dataset_in.image_content and dataset_in.image_extension:
            if dataset_in.image_extension not in [".jpg", ".jpeg", ".png"]:
                raise DatasetValidationException("Invalid image format. Use JPG, JPEG or PNG.")

            file_name = f"{uuid.uuid4()}{dataset_in.image_extension}"

            upload_path.mkdir(parents=True, exist_ok=True)
            
            try:
                with open(upload_path / file_name, "wb") as f:
                    f.write(dataset_in.image_content)
                image_url = f"/static/uploads/datasets/{file_name}"
            except Exception as e:
                logger.error(f"Failed to write file: {e}")
                raise DatasetValidationException("Could not save image.")
            
        dataset_dict = dataset_in.model_dump(exclude={
            "owners", "image_content", "image_extension", "uploaded_by_user_id"
        })

        db_dataset = Dataset(
            **dataset_dict,
            image_url=image_url,
            uploaded_by_user_id=user_id,
            is_deleted=False,
            keywords_number=len(dataset_in.keywords),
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
            if file_name:
                file_path = upload_path / file_name
                if file_path.exists():
                    os.remove(file_path)
                    
            logger.error(f"Critical Database Error during creation: {e}")
            raise InternalServerException("Could not create dataset. Please try again later.")


    async def get_dataset(self, dataset_id: int, current_user: User) -> Dataset:
        dataset = await self.repository.get_by_id(dataset_id)

        if not dataset or dataset.is_deleted:
            raise EntityNotFoundException("Dataset")
        
        if current_user.role != UserRole.ADMIN and dataset.uploaded_by_user_id != current_user.id:
            raise EntityNotFoundException("Dataset")
        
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


    async def update_dataset(self, user_id: int, dataset_id: int, dataset_in: DatasetUpdate) -> Dataset:
        db_dataset = await self.repository.get_by_id(dataset_id)

        if not db_dataset or db_dataset.uploaded_by_user_id != user_id:
            raise DatasetValidationException("Could not update dataset.")
        
        await self._validate_all_orcids(dataset_in.owners)

        # Image treatment
        old_image_path = None
        new_file_name = None
        image_url = db_dataset.image_url

        if dataset_in.image_content and dataset_in.image_extension:
            if dataset_in.image_extension.lower() not in [".jpg", ".jpeg", ".png"]:
                raise DatasetValidationException("Invalid image format. Use JPG, JPEG or PNG.")

            new_file_name = f"{uuid.uuid4()}{dataset_in.image_extension}"
            upload_path = settings.UPLOAD_DIR
            upload_path.mkdir(parents=True, exist_ok=True)

            if db_dataset.image_url:
                old_image_path = settings.UPLOAD_DIR / db_dataset.image_url.split("/")[-1]

            try:
                with open(upload_path / new_file_name, "wb") as f:
                    f.write(dataset_in.image_content)
                image_url = f"/static/uploads/datasets/{new_file_name}"
            except Exception as e:
                logger.error(f"Failed to save new image: {e}")
                raise InternalServerException("Could not save the new image.")
        
        try:
            db_dataset.title = dataset_in.title
            db_dataset.abstract = dataset_in.abstract
            db_dataset.description = dataset_in.description
            db_dataset.keywords = dataset_in.keywords
            db_dataset.keywords_number = len(dataset_in.keywords)
            db_dataset.image_url = image_url

            # Update owners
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

            # if the database update is successful, we can safely remove the old image file if it exists
            if old_image_path and old_image_path.exists():
                try:
                    os.remove(old_image_path)
                except Exception as e:
                    logger.warning(f"Old image {old_image_path} could not be removed after update: {e}")
            
            return db_dataset
        
        except Exception as e:
            await self.repository.db.rollback()
            if new_file_name:
                new_file_path = settings.UPLOAD_DIR / new_file_name
                if new_file_path.exists():
                    os.remove(new_file_path)
            
            logger.error(f"Update failed for dataset {dataset_id}: {e}")
            raise InternalServerException("Internal error during dataset update.")


    async def delete_dataset(
        self,
        user_id: int,
        dataset_id: int,
        password: str,
        current_user_hashed_password: str
    ) -> GenericMessage:
        
        dataset = await self.repository.get_by_id(dataset_id)
        if not dataset or dataset.is_deleted:
            raise EntityNotFoundException("Dataset")
        
        if dataset.uploaded_by_user_id != user_id:
            raise DatasetValidationException("Could not delete dataset.")
        
        if not verify_password(password, current_user_hashed_password):
            raise AuthenticationException("Incorrect password. Deletion aborted.")
        
        image_to_delete = None
        if dataset.image_url:
            image_to_delete = settings.UPLOAD_DIR / dataset.image_url.split("/")[-1]
        
        # Soft delete
        try:
            dataset.is_deleted = True
            dataset.image_url = None # Remove image reference from thedatabase
            
            await self.repository.save(dataset)
            await self.repository.db.commit()

            # Only delete the file after the database transaction is successful to maintain consistency.
            # If the database operation fails, the exception block will be executed and the file will remain intact.
            if image_to_delete and image_to_delete.exists():
                try:
                    os.remove(image_to_delete)
                except Exception as e:
                    logger.warning(f"Database updated but failed to remove file {image_to_delete}: {e}")

            return GenericMessage(message="Dataset has been disabled successfully.")

        except Exception as e:
            await self.repository.db.rollback()
            logger.error(f"Failed to delete dataset {dataset_id}: {str(e)}")
            raise InternalServerException("An internal error occurred while deleting the dataset.")
        
    async def _validate_all_orcids(self, owners):
        """
        Auxiliary method to validate ORCID identifiers paralely.
        """
        tasks = []
        orcid_map = {}

        for owner in owners:
            if owner.orcid_id:
                tasks.append(validate_orcid_exists(owner.orcid_id))
                orcid_map[owner.orcid_id] = owner.orcid_id
        
        if not tasks:
            return
        
        results = await asyncio.gather(*tasks, return_expcetions=True)
        for result in results:
            if isinstance(result, Exception):
                logger.error(f"Error validating ORCID: {result}")
                raise DatasetValidationException("Error validating ORCID identifiers.")
            
            if not result:
                invalid_orcids = [orcid for orcid, oid in orcid_map.items() if oid == result]
                logger.warning(f"Invalid ORCID identifiers: {invalid_orcids}")
                raise DatasetValidationException(
                    "One or more ORCID identifiers are invalid."
                )