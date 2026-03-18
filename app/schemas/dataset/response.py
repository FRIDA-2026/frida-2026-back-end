from pydantic import BaseModel, ConfigDict
from typing import List, Optional


class OwnerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    first_name: str
    last_name: str
    orcid_id: Optional[str] = None


class DatasetGetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    abstract: str
    description: str
    keywords: List[str]
    keywords_number: int
    owners: List[OwnerResponse]
    owners_number: int
    image_url: Optional[str] = None
    uploaded_by_user_id: int
    is_deleted: bool