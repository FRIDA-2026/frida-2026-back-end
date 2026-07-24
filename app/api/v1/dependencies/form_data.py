import json
import os
from typing import Annotated

from fastapi import Depends, File, Form, UploadFile
from pydantic import ValidationError

from app.api.v1.dependencies.auth import CurrentUser
from app.core.exceptions import DatasetValidationException
from app.schemas.dataset.request import DatasetCreate, DatasetUpdate, OwnerCreate


def _parse_owners_json(owners_json: str) -> list[OwnerCreate]:
    try:
        owners_data = json.loads(owners_json)
        return [OwnerCreate(**o) for o in owners_data]
    except (json.JSONDecodeError, ValidationError) as e:
        raise DatasetValidationException("Invalid owners format. Expected a JSON array of owner objects.") from e


async def _process_image(image_file: UploadFile | None) -> tuple[bytes | None, str | None]:
    if not image_file or not image_file.filename:
        return None, None

    # Size validation without reading the entire file into memory
    max_file_size = 5 * 1024 * 1024
    image_file.file.seek(0, 2)
    size = image_file.file.tell()
    image_file.file.seek(0)

    if size > max_file_size:
        raise DatasetValidationException("File too large. Maximum is 5MB.")

    allowed_extensions = {".jpg", ".jpeg", ".png"}
    allowed_mime_types = {"image/jpeg", "image/png"}
    ext = os.path.splitext(image_file.filename)[1].lower()
    if ext not in allowed_extensions or image_file.content_type not in allowed_mime_types:
        raise DatasetValidationException("Invalid file type. Only JPG and PNG are allowed.")

    content = await image_file.read()

    if ext == ".png" and not content.startswith(b"\x89PNG"):
        raise DatasetValidationException("Invalid image content for PNG.")
    if ext in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8"):
        raise DatasetValidationException("Invalid image content for JPEG.")

    return content, ext


async def get_validated_image(image_file: UploadFile | None = File(None)) -> tuple[bytes, str] | None:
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
    image_file: UploadFile | None = File(None),
) -> DatasetCreate:

    owners = _parse_owners_json(owners_json)

    try:
        return DatasetCreate(
            title=title,
            abstract=abstract,
            description=description,
            keywords=[k.strip() for k in keywords.split(",") if k.strip()],
            owners=owners,
        )
    except ValidationError as e:
        raise DatasetValidationException(message=e.errors()[0]["msg"]) from e


async def get_dataset_update_image(
    image_file: UploadFile | None = File(None),
) -> tuple[bytes, str] | None:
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
    image_file: UploadFile | None = File(None),
) -> DatasetUpdate:

    owners = _parse_owners_json(owners_json)

    try:
        return DatasetUpdate(
            title=title,
            abstract=abstract,
            description=description,
            keywords=[k.strip() for k in keywords.split(",") if k.strip()],
            owners=owners,
        )
    except ValidationError as e:
        raise DatasetValidationException(message=e.errors()[0]["msg"]) from e


DatasetCreateDep = Annotated[DatasetCreate, Depends(get_dataset_form_data)]
DatasetUpdateDep = Annotated[DatasetUpdate, Depends(get_dataset_update_form_data)]
UpdateImageDep = Annotated[tuple[bytes, str] | None, Depends(get_dataset_update_image)]
ValidatedImage = Annotated[tuple[bytes, str] | None, Depends(get_validated_image)]
