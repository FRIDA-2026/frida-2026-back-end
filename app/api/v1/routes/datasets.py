from fastapi import APIRouter, Depends
from app.schemas.dataset.response import DatasetResponse
from app.schemas.dataset.request import DatasetCreate
from app.api.v1.dependencies.dataset_service import get_dataset_service
from app.services.dataset import DatasetService

router = APIRouter()

#TO DO
@router.get("/{dataset_id}", summary="#TODO - Get Dataset")
async def get_dataset(dataset_id: int, service: DatasetService = Depends(get_dataset_service)):
    return {"id": dataset_id}