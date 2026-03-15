from pydantic import BaseModel, Field, field_validator
from typing import List, Optional


class OwnerCreate(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=50)
    last_name: str = Field(..., min_length=1, max_length=50)
    orcid_id: Optional[str] = Field(None, min_length=20, max_length=20)


class DatasetCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    abstract: str = Field(..., min_length=1, max_length=500)
    description: str
    keywords: List[str]
    image_content: Optional[bytes] = None
    image_extension: Optional[str] = None
    owners: List[OwnerCreate] = []

    @field_validator("keywords")
    @classmethod
    def check_keywords_count(cls, v: List[str]) -> List[str]:
        if not v or len(v) < 3:
            raise ValueError("At least 3 keywords are required.")
        return v