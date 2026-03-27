from fastapi import Form, File, UploadFile, Depends
from typing import Optional, Annotated, List, Tuple
from pydantic import ValidationError
import os
import json

from app.schemas.dataset.request import DatasetCreate, DatasetUpdate
from app.api.v1.dependencies.auth import CurrentUser
from app.schemas.dataset.request import OwnerCreate
from app.core.exceptions import DatasetValidationException


def _parse_owners_json(owners_json: str) -> List[OwnerCreate]:
    try:
        owners_data = json.loads(owners_json)
        return [OwnerCreate(**o) for o in owners_data]
    except (json.JSONDecodeError, ValidationError):
        raise DatasetValidationException("Invalid owners format. Expected a JSON array of owner objects.")
    
    
async def _process_image(image_file: Optional[UploadFile]) -> Tuple[Optional[bytes], Optional[str]]:
    if not image_file or not image_file.filename:
        return None, None
    
    MAX_FILE_SIZE = 5 * 1024 * 1024 # 5 MB
    image_file.file.seek(0, 2) # Move to end of file to get size
    size = image_file.file.tell() # Get file size
    image_file.file.seek(0) # Reset file pointer to beginning

    if size > MAX_FILE_SIZE:
        raise DatasetValidationException(f"File too large. Maximum size is {MAX_FILE_SIZE // (1024*1024)}MB.")
    
    ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png"}
    ALLOWED_MIME_TYPES = {"image/jpeg", "image/png"}

    ext = os.path.splitext(image_file.filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS or image_file.content_type not in ALLOWED_MIME_TYPES:
        raise DatasetValidationException("Invalid file type. Only JPG and PNG are allowed.")
    
    content = await image_file.read()
    return content, ext


async def get_dataset_form_data(
    current_user: CurrentUser,
    title: str = Form(...),
    abstract: str = Form(...),
    description: str = Form(...),
    keywords: str = Form(...),
    owners_json: str = Form(..., alias="owners"),
    image_file: Optional[UploadFile] = File(None),
) -> DatasetCreate:
    
    owners = _parse_owners_json(owners_json)
    content, extension = await _process_image(image_file)

    try:
        return DatasetCreate(
            title=title,
            abstract=abstract,
            description=description,
            keywords=[k.strip() for k in keywords.split(",") if k.strip()],
            image_content=content,
            image_extension=extension,
            owners=owners,
            uploaded_by_user_id=current_user.id,
        )
    except ValidationError as e:
        raise DatasetValidationException(message=e.errors()[0]["msg"])


async def get_dataset_update_form_data(
    title: str = Form(...),
    abstract: str = Form(...),
    description: str = Form(...),
    keywords: str = Form(...),
    owners_json: str = Form(..., alias="owners"),
    image_file: Optional[UploadFile] = File(None),
) -> DatasetUpdate:
    
    owners = _parse_owners_json(owners_json)
    content, extension = await _process_image(image_file)

    try:
        return DatasetUpdate(
            title=title,
            abstract=abstract,
            description=description,
            keywords=[k.strip() for k in keywords.split(",") if k.strip()],
            image_content=content,
            image_extension=extension,
            owners=owners
        )
    except ValidationError as e:
        raise DatasetValidationException(message=e.errors()[0]["msg"])


DatasetCreateDep = Annotated[DatasetCreate, Depends(get_dataset_form_data)]
DatasetUpdateDep = Annotated[DatasetUpdate, Depends(get_dataset_update_form_data)]