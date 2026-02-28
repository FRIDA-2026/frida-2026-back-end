from fastapi import APIRouter
from app.schemas.dataset.response import DatasetResponse
from app.schemas.dataset.request import DatasetCreate
from app.api.v1.dependencies.services import DatasetServiceDep

router = APIRouter()

#TO DO
@router.get("/{dataset_id}", summary="#TODO - Get Dataset")
async def get_dataset(dataset_id: int, service: DatasetServiceDep):
    return {"id": dataset_id}