from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.form_data import UpdateImageDep, ValidatedImage
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.api.v1.dependencies.services import DatasetServiceDep
from app.core.config import settings
from app.core.exceptions import DatasetValidationException
from app.schemas.common import GenericMessage
from app.schemas.dataset.request import ColumnSuggestionRequest, DatasetCreate, DatasetDeleteRequest, DatasetUpdateJson
from app.schemas.dataset.response import (
    ColumnSuggestionResponse,
    DatasetFormatsResponse,
    DatasetGetResponse,
    DatasetPreviewResponse,
    DatasetUploadImageResponse,
)
from app.schemas.pagination import PaginatedResponse
from app.schemas.task import ActiveTaskResponse
from app.services.formats.base import ExportFormat, Format

router = APIRouter()


@router.get(
    "/",
    response_model=PaginatedResponse[DatasetGetResponse],
    summary="List all datasets with pagination, filtering and sorting",
)
async def list_datasets(current_user: CurrentUser, dataset_service: DatasetServiceDep, query_options: QueryParamsDep):
    """
    Lists all available datasets with pagination, filtering and sorting.
    By default, only non-deleted datasets are returned.
    Any authenticated user can access this endpoint.
    """
    return await dataset_service.list_datasets(query_options, current_user)


@router.get(
    "/me",
    response_model=PaginatedResponse[DatasetGetResponse],
    summary="List my datasets with pagination, filtering and sorting",
)
async def list_my_datasets(
    current_user: CurrentUser, dataset_service: DatasetServiceDep, query_options: QueryParamsDep
):
    """
    Lists only the datasets uploaded by the current user with pagination, filtering and sorting.
    By default, only non-deleted datasets are returned.
    """
    return await dataset_service.list_my_datasets(query_options, current_user)


@router.get(
    "/formats",
    response_model=DatasetFormatsResponse,
    summary="Get allowed dataset formats for upload and download",
)
async def get_dataset_formats(current_user: CurrentUser):
    """
    Returns the allowed formats for dataset upload (Format) and download (ExportFormat).
    Requires authentication.
    """
    return DatasetFormatsResponse(
        upload=[f.value for f in Format],
        download=[f.value for f in ExportFormat],
        max_file_size_bytes=settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024,
    )


@router.get("/{dataset_id}", response_model=DatasetGetResponse, summary="Get dataset by ID")
async def get_dataset(current_user: CurrentUser, dataset_id: int, dataset_service: DatasetServiceDep):
    """
    Retrieves a specific dataset by its ID.
    """
    return await dataset_service.get_dataset(dataset_id, current_user)


@router.post("/", response_model=DatasetGetResponse, summary="Create a new dataset")
async def create_dataset(current_user: CurrentUser, dataset_in: DatasetCreate, dataset_service: DatasetServiceDep):
    """
    Creates a new dataset with optional image and at least one owner.
    """
    return await dataset_service.create_dataset(current_user.id, dataset_in)


@router.post("/{dataset_id}/image", response_model=DatasetUploadImageResponse)
async def upload_image(
    current_user: CurrentUser, dataset_id: int, dataset_service: DatasetServiceDep, image_data: ValidatedImage
):
    """
    Uploads an image for the specified dataset.
    """
    if not image_data:
        raise DatasetValidationException("Image file is required for upload.")
    content, extension = image_data
    url = await dataset_service.upload_dataset_image(dataset_id, current_user, content, extension)
    return DatasetUploadImageResponse(image_url=url)


@router.put("/{dataset_id}", response_model=DatasetGetResponse, summary="Update dataset data (JSON)")
async def update_dataset_data(
    current_user: CurrentUser, dataset_id: int, dataset_in: DatasetUpdateJson, dataset_service: DatasetServiceDep
):
    """
    Updates dataset data via JSON body (title, abstract, description, keywords, owners).
    All fields are required when updating.
    """
    return await dataset_service.update_dataset(current_user, dataset_id, dataset_in)


@router.put("/{dataset_id}/image", response_model=DatasetUploadImageResponse)
async def update_dataset_image(
    current_user: CurrentUser, dataset_id: int, dataset_service: DatasetServiceDep, image_data: UpdateImageDep
):
    """
    Updates the image for the specified dataset. Accepts image files in form-data format.
    Supported formats: JPG, JPEG, PNG (max 5MB).
    """
    if not image_data:
        raise DatasetValidationException("Image file is required for upload.")
    content, extension = image_data
    url = await dataset_service.update_dataset_image(dataset_id, current_user, content, extension)
    return DatasetUploadImageResponse(image_url=url)


@router.delete("/{dataset_id}", response_model=GenericMessage, summary="Permanently delete a dataset")
async def delete_dataset(
    current_user: CurrentUser, dataset_id: int, confirmation: DatasetDeleteRequest, dataset_service: DatasetServiceDep
):
    """
    Permanently deletes a dataset after verifying the user's password.
    Only the dataset creator can perform this action.
    Associated files are also removed after the database deletion is committed.
    """
    return await dataset_service.delete_dataset(
        user=current_user,
        dataset_id=dataset_id,
        password=confirmation.password,
    )


@router.get("/{dataset_id}/download", summary="Download a processed dataset")
async def download_dataset(
    current_user: CurrentUser,
    dataset_id: int,
    dataset_service: DatasetServiceDep,
    format: ExportFormat = Query(ExportFormat.CSV, description="Export format for the download"),
):
    """
    Downloads a processed dataset in the specified format, streamed and
    converted on-the-fly from the canonical Parquet file.
    The dataset must have been processed before it can be downloaded.
    Any authenticated user can download any dataset.
    """
    chunks, filename, media_type = await dataset_service.download_dataset(dataset_id, current_user, format)
    return StreamingResponse(
        chunks,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{dataset_id}/preview", response_model=DatasetPreviewResponse, summary="Preview dataset contents")
async def preview_dataset(current_user: CurrentUser, dataset_id: int, dataset_service: DatasetServiceDep):
    """
    Returns a preview of the processed dataset: first 5 rows and
    per-column statistics (count, unique, dtype, top values, etc.).
    """
    return await dataset_service.preview_dataset(dataset_id, current_user)


@router.post(
    "/{dataset_id}/column-suggestions",
    response_model=list[ColumnSuggestionResponse],
    summary="Get suggested columns to anonymize",
)
async def get_column_suggestions(
    current_user: CurrentUser,
    dataset_id: int,
    payload: ColumnSuggestionRequest,
    dataset_service: DatasetServiceDep,
):
    """
    Suggests which columns of the dataset should be anonymized. The client sends
    only the columns it wants evaluated (those with a description); the backend
    computes the statistical features and PII detectors from the upload file,
    then asks Laya for the decision.

    Requires the dataset to be in UPLOADED status (raw file available).
    """
    return await dataset_service.get_column_suggestions(dataset_id, current_user, payload.columns)


@router.get(
    "/{dataset_id}/active-task",
    response_model=ActiveTaskResponse,
    summary="Get active processing task for a dataset",
)
async def get_active_task(current_user: CurrentUser, dataset_id: int, dataset_service: DatasetServiceDep):
    """
    Returns the active (PENDING or PROCESSING) task for a dataset.
    Falls back to the most recent task so the frontend can show its final state.
    """

    task = await dataset_service.task_repository.get_active_by_dataset(dataset_id)
    if not task:
        task = await dataset_service.task_repository.get_latest_by_dataset(dataset_id)
    if not task:
        return ActiveTaskResponse(task_id=None)

    return ActiveTaskResponse(
        task_id=task.task_id,
        status=task.status,
        meta_data=task.meta_data,
    )
