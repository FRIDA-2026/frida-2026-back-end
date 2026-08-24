from pydantic import BaseModel, ConfigDict


class OwnerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    first_name: str
    last_name: str
    orcid_id: str | None = None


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
    keywords: list[str]
    keywords_number: int
    owners: list[OwnerResponse]
    owners_number: int
    image_url: str | None = None
    uploaded_by: DatasetUploaderResponse
    is_deleted: bool
    status: str  # Dataset lifecycle status: METADATA_ONLY, PROCESSING, PROCESSED
    original_format: str
    anonymization_algorithm: str | None = None
    # canonical_path: Optional[str] = None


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
    top_values: list[dict]  # [{"value": ..., "count": ...}, ...]
    min_value: float | None = None
    max_value: float | None = None
    mean: float | None = None


class DatasetPreviewResponse(BaseModel):
    total_rows: int
    total_columns: int
    preview_rows: list[dict]  # First 5 rows
    columns: list[ColumnStatResponse]


class ColumnSchema(BaseModel):
    name: str
    dtype: str
    null_count: int
    unique_count: int
    min_value: float | None = None
    max_value: float | None = None

class UploadDatasetResponse(BaseModel):
    file_name: str
    columns: list[ColumnSchema]
    file_size_mb: float