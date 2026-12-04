from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError


class OwnerCreate(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=50)
    last_name: str = Field(..., min_length=1, max_length=50)
    orcid_id: str | None = Field(None, min_length=19, max_length=19)


class DatasetBase(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    abstract: str = Field(..., min_length=1, max_length=500)
    description: str
    keywords: list[str] = Field(...)
    owners: list[OwnerCreate] = Field(..., min_length=1)

    @field_validator("keywords", mode="before")
    @classmethod
    def transform_keywords(cls, v):
        if isinstance(v, str):
            return [k.strip() for k in v.split(",") if k.strip()]
        return v

    @field_validator("keywords")
    @classmethod
    def check_keywords_count(cls, v: list[str]) -> list[str]:
        if not v or len(v) < 3:
            raise PydanticCustomError("too_few_keywords", "At least 3 keywords are required.")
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
    keywords: list[str] = Field(...)
    owners: list[OwnerCreate] = Field(..., min_length=1)

    @field_validator("keywords", mode="before")
    @classmethod
    def transform_keywords(cls, v):
        if isinstance(v, str):
            return [k.strip() for k in v.split(",") if k.strip()]
        return v

    @field_validator("keywords")
    @classmethod
    def check_keywords_count(cls, v: list[str]) -> list[str]:
        if not v or len(v) < 3:
            raise PydanticCustomError("too_few_keywords", "At least 3 keywords are required.")
        return v


class DatasetDeleteRequest(BaseModel):
    password: str


class ColumnSuggestionInput(BaseModel):
    column_name: str
    column_description: str


class ColumnSuggestionRequest(BaseModel):
    columns: list[ColumnSuggestionInput]
