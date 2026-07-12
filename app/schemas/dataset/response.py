from pydantic import BaseModel, ConfigDict
from typing import List, Optional


class OwnerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    first_name: str
    last_name: str
    orcid_id: Optional[str] = None


class UserSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    first_name: str
    last_name: str


class DatasetUploaderResponse(BaseModel):
    """Limited user information for dataset uploader (email not exposed)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    first_name: str
    last_name: str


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
    uploaded_by: DatasetUploaderResponse
    is_deleted: bool
    status: str  # Dataset lifecycle status: METADATA_ONLY, PROCESSING, PROCESSED
    anonymization_algorithm: Optional[str] = None
    #file_path: Optional[str] = None


class DatasetUploadImageResponse(BaseModel):
    image_url: str


class DatasetUploadedResponse(BaseModel):
    status: str
    task_id: str
    message: str


class ColumnStatResponse(BaseModel):
    name: str
    dtype: str  # "numeric" | "categorical" | "datetime"
    count: int
    unique: int
    null_count: int
    top_values: List[dict]  # [{"value": ..., "count": ...}, ...]
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    mean: Optional[float] = None


class DatasetPreviewResponse(BaseModel):
    total_rows: int
    total_columns: int
    preview_rows: List[dict]  # First 5 rows
    columns: List[ColumnStatResponse]