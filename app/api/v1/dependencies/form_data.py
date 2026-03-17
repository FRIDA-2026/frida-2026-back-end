from fastapi import Form, File, UploadFile, Depends
from typing import Optional, Annotated
from pydantic import ValidationError
import os
import json

from app.schemas.dataset.request import DatasetCreate
from app.api.v1.dependencies.auth import CurrentUser
from app.schemas.dataset.request import OwnerCreate
from app.core.exceptions import DatasetValidationException


async def get_dataset_form_data(
    current_user: CurrentUser,
    title: str = Form(...),
    abstract: str = Form(...),
    description: str = Form(...),
    keywords: str = Form(...),
    owners_json: str = Form(..., alias="owners"),
    image_file: Optional[UploadFile] = File(None),
) -> DatasetCreate:
    
    try:
        owners_data = json.loads(owners_json)
        owners = [OwnerCreate(**o) for o in owners_data]
    except (json.JSONDecodeError, ValidationError):
        raise DatasetValidationException("Invalid owners format. Expected a JSON array of owner objects.")
    
    
    content = None
    extension = None
    if image_file:
        content = await image_file.read()
        extension = os.path.splitext(image_file.filename)[1].lower()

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


DatasetCreateDep = Annotated[DatasetCreate, Depends(get_dataset_form_data)]