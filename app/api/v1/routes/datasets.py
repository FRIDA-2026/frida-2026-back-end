from fastapi import APIRouter
from fastapi import UploadFile, File

from app.api.v1.dependencies.services import DatasetServiceDep
from app.api.v1.dependencies.form_data import (
    DatasetUpdateDep,
    _process_image
)
from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.schemas.dataset.request import DatasetCreate
from app.schemas.dataset.response import (
    DatasetGetResponse,
    DatasetUploadImageResponse,
    DatasetUploadedResponse
)
from app.schemas.pagination import PaginatedResponse
from app.schemas.common import GenericMessage
from app.schemas.dataset.request import DatasetDeleteRequest
from app.core.exceptions import DatasetFileTypeException

router = APIRouter()

@router.get("/{dataset_id}", response_model=DatasetGetResponse, summary="Get dataset by ID")
async def get_dataset(
    current_user: CurrentUser,
    dataset_id: int, 
    dataset_service: DatasetServiceDep):
    """
    Retrieves a specific dataset by its ID.
    """
    return await dataset_service.get_dataset(dataset_id, current_user)


@router.get("/", response_model=PaginatedResponse[DatasetGetResponse], summary="List datasets with pagination, filtering and sorting")
async def list_datasets(
    current_user: CurrentUser,
    dataset_service: DatasetServiceDep,
    query_options: QueryParamsDep
):
    """
    Lists datasets with pagination, filtering and sorting. By default, only non-deleted datasets are returned.
    """
    return await dataset_service.list_datasets(query_options, current_user)


@router.post("/", response_model=DatasetGetResponse, summary="Create a new dataset")
async def create_dataset(
    current_user: CurrentUser,
    dataset_in: DatasetCreate, 
    dataset_service: DatasetServiceDep):
    """
    Creates a new dataset with optional image and at least one owner.
    """
    return await dataset_service.create_dataset(current_user.id, dataset_in)


@router.post("/{dataset_id}/image", response_model=DatasetUploadImageResponse)
async def upload_image(
    current_user: CurrentUser,
    dataset_id: int,
    dataset_service: DatasetServiceDep, 
    image_file: UploadFile = File(...)
):
    content, extension = await _process_image(image_file)
    url = await dataset_service.upload_dataset_image(dataset_id, current_user, content, extension)
    return DatasetUploadImageResponse(image_url=url)


@router.post("/{dataset_id}/files", response_model=DatasetUploadedResponse)
async def upload_csv(
    current_user: CurrentUser,
    dataset_id: int,
    dataset_service: DatasetServiceDep,
    file: UploadFile = File(...)
):
    if not file.filename.endswith(".csv"):
        raise DatasetFileTypeException("Only CSV files are allowed.")
    
    content = await file.read()
    return await dataset_service.process_csv_upload(dataset_id, current_user, content, file.filename)


@router.put("/{dataset_id}", response_model=DatasetGetResponse, summary="Update a dataset")
async def update_dataset(
    current_user: CurrentUser,
    dataset_id: int,
    dataset_in: DatasetUpdateDep,
    dataset_service: DatasetServiceDep
):
    """
    Updates an existing dataset. All fields defined in the update payload are required. 
    Owners must always be provided; sending an empty list will remove all existing owners.
    """
    return await dataset_service.update_dataset(current_user, dataset_id, dataset_in)


@router.post("/{dataset_id}/delete", response_model=GenericMessage, summary="Delete a dataset")
async def delete_dataset(
    current_user: CurrentUser,
    dataset_id: int,
    confirmation: DatasetDeleteRequest,
    dataset_service: DatasetServiceDep
):
    """
    Soft-deletes a dataset after verifying the user's password. The dataset is not permanently removed from the database, but marked as deleted.
    """
    return await dataset_service.delete_dataset(
        user=current_user,
        dataset_id=dataset_id,
        password=confirmation.password,
    )