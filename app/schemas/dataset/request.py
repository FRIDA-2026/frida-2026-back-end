from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError
from typing import List, Optional


class OwnerCreate(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=50)
    last_name: str = Field(..., min_length=1, max_length=50)
    orcid_id: Optional[str] = Field(None, min_length=19, max_length=19)


class DatasetBase(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    abstract: str = Field(..., min_length=1, max_length=500)
    description: str
    keywords: List[str] = Field(...)
    owners: List[OwnerCreate] = Field(..., min_length=1)

    @field_validator("keywords", mode="before")
    @classmethod
    def transform_keywords(cls, v):
        if isinstance(v, str):
            return [k.strip() for k in v.split(",") if k.strip()]
        return v

    @field_validator("keywords")
    @classmethod
    def check_keywords_count(cls, v: List[str]) -> List[str]:
        if not v or len(v) < 3:
            raise PydanticCustomError(
                "too_few_keywords", "At least 3 keywords are required."
            )
        return v


class DatasetCreate(DatasetBase):
    pass


class DatasetUpdate(DatasetBase):
    """Update dataset with all fields (used internally with form-data)."""

    pass


class DatasetUpdateJson(BaseModel):
    """Update dataset data via JSON (without image)."""

    title: str = Field(..., min_length=1, max_length=255)
    abstract: str = Field(..., min_length=1, max_length=500)
    description: str
    keywords: List[str] = Field(...)
    owners: List[OwnerCreate] = Field(..., min_length=1)

    @field_validator("keywords", mode="before")
    @classmethod
    def transform_keywords(cls, v):
        if isinstance(v, str):
            return [k.strip() for k in v.split(",") if k.strip()]
        return v

    @field_validator("keywords")
    @classmethod
    def check_keywords_count(cls, v: List[str]) -> List[str]:
        if not v or len(v) < 3:
            raise PydanticCustomError(
                "too_few_keywords", "At least 3 keywords are required."
            )
        return v


class DatasetDeleteRequest(BaseModel):
    password: str
