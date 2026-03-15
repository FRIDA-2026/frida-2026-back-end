from fastapi import Form, File, UploadFile, Depends
from typing import Optional, Annotated
import os

from app.schemas.dataset.request import DatasetCreate
from app.api.v1.dependencies.auth import CurrentUser
from app.schemas.dataset.request import OwnerCreate


async def get_dataset_form_data(
    current_user: CurrentUser,
    title: str = Form(...),
    abstract: str = Form(...),
    description: str = Form(...),
    keywords: str = Form(...),
    image_file: Optional[UploadFile] = File(None),
) -> DatasetCreate:
    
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
        owners=[
            OwnerCreate(
                first_name=current_user.first_name,
                last_name=current_user.last_name
            )
        ]
    )


DatasetCreateDep = Annotated[DatasetCreate, Depends(get_dataset_form_data)]