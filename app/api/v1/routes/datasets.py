from fastapi import APIRouter

from app.api.v1.dependencies.services import DatasetServiceDep
from app.api.v1.dependencies.form_data import DatasetCreateDep
from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.schemas.dataset.response import (
    DatasetGetResponse
)
from app.schemas.pagination import PaginatedResponse
from app.schemas.common import GenericMessage
from app.schemas.dataset.request import DatasetDeleteRequest

router = APIRouter()

@router.get("/{dataset_id}", response_model=DatasetGetResponse, summary="#TODO - Get Dataset")
async def get_dataset(
    current_user: CurrentUser,
    dataset_id: int, 
    dataset_service: DatasetServiceDep):
    return await dataset_service.get_dataset(dataset_id)


@router.get("/", response_model=PaginatedResponse[DatasetGetResponse], summary="List Datasets")
async def list_datasets(
    currrent_user: CurrentUser,
    dataset_service: DatasetServiceDep,
    query_options: QueryParamsDep
):
    return await dataset_service.list_datasets(query_options, currrent_user)


@router.post("/", response_model=DatasetGetResponse, summary="Create a new dataset")
async def create_dataset(
    current_user: CurrentUser,
    dataset_in: DatasetCreateDep, 
    dataset_service: DatasetServiceDep):
    """
    Creates a new dataset with optional image and at least one owner.
    """
    return await dataset_service.create_dataset(current_user.id, dataset_in)


@router.post("/{dataset_id}/delete", response_model=GenericMessage, summary="Delete a dataset")
async def delete_dataset(
    current_user: CurrentUser,
    dataset_id: int,
    confirmation: DatasetDeleteRequest,
    dataset_service: DatasetServiceDep
):
    return await dataset_service.delete_dataset(
        user_id=current_user.id,
        dataset_id=dataset_id,
        password=confirmation.password,
        current_user_hashed_password=current_user.hashed_password
    )