from fastapi import Form, File, UploadFile, Depends
from typing import Optional, Annotated, List, Tuple
from pydantic import ValidationError
import os
import json

from app.schemas.dataset.request import DatasetCreate, DatasetUpdate, DatasetUpdateJson
from app.api.v1.dependencies.auth import CurrentUser
from app.schemas.dataset.request import OwnerCreate
from app.core.exceptions import (
    DatasetValidationException,
    DatasetFileTypeException
)

def _parse_owners_json(owners_json: str) -> List[OwnerCreate]:
    try:
        owners_data = json.loads(owners_json)
        return [OwnerCreate(**o) for o in owners_data]
    except (json.JSONDecodeError, ValidationError):
        raise DatasetValidationException("Invalid owners format. Expected a JSON array of owner objects.")
    
    
async def _process_image(image_file: Optional[UploadFile]) -> Tuple[Optional[bytes], Optional[str]]:
    if not image_file or not image_file.filename:
        return None, None
    
    # Size validation without reading the entire file into memory
    MAX_FILE_SIZE = 5 * 1024 * 1024
    image_file.file.seek(0, 2)
    size = image_file.file.tell()
    image_file.file.seek(0)

    if size > MAX_FILE_SIZE:
        raise DatasetValidationException("File too large. Maximum is 5MB.")
    
    ext = os.path.splitext(image_file.filename)[1].lower()
    if ext not in {".jpg", ".jpeg", ".png"}:
        raise DatasetValidationException("Invalid file type. Only JPG and PNG are allowed.")
    
    content = await image_file.read()
    return content, ext


async def valid_csv_file(file: UploadFile = File(...)) -> UploadFile:
    if not file.filename.endswith(".csv"):
        raise DatasetFileTypeException("Only CSV files are allowed.")
    return file


async def get_validated_image(image_file: Optional[UploadFile] = File(None)) -> Optional[Tuple[bytes, str]]:
    if not image_file:
        return None
    content, ext = await _process_image(image_file)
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


async def get_dataset_update_json(
    title: str,
    abstract: str,
    description: str,
    keywords: List[str],
    owners: List[OwnerCreate],
) -> DatasetUpdateJson:
    """Process dataset update from JSON body."""
    try:
        return DatasetUpdateJson(
            title=title,
            abstract=abstract,
            description=description,
            keywords=keywords,
            owners=owners
        )
    except ValidationError as e:
        raise DatasetValidationException(message=e.errors()[0]["msg"])


async def get_dataset_update_image(
    image_file: Optional[UploadFile] = File(None),
) -> Optional[Tuple[bytes, str]]:
    """Process image update from form-data."""
    if not image_file:
        return None
    content, ext = await _process_image(image_file)
    return content, ext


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
DatasetUpdateJsonDep = Annotated[DatasetUpdateJson, Depends(get_dataset_update_json)]
UpdateImageDep = Annotated[Optional[Tuple[bytes, str]], Depends(get_dataset_update_image)]
ValidatedImage = Annotated[Optional[Tuple[bytes, str]], Depends(get_validated_image)]
CsvFile = Annotated[UploadFile, Depends(valid_csv_file)]