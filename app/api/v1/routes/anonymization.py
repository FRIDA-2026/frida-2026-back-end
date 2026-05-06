from fastapi import APIRouter, UploadFile
from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.services import AnonymizationServiceDep
from fastapi import Form, File, Depends
from app.schemas.anonymization import ProportionalRequest
import json

from app.schemas.anonymization import (
    ProportionalRequest,
    StructureAwareRequest,
    AnonymizationConfigRequest
)

router = APIRouter() 

@router.get("/algorithms")
async def list_algorithms(
    current_user: CurrentUser,
    service: AnonymizationServiceDep
):
    """
    Returns the available anon methods along with their required parameters.
    """
    return service.get_algorithms()

@router.post("/anon/config")
async def anonymization_config(
    request: AnonymizationConfigRequest,
    current_user: CurrentUser,
    service: AnonymizationServiceDep
):
    """
    Validate if the provided columns and parameters are compatible with the selected algorithm.
    """
    service.validate_config(request.columns, request.algorithm, request.params)
    return {"message": "Configuration is valid."}

def parse_proportional_json(data: str = Form(...)):
    return ProportionalRequest(**json.loads(data))

def parse_structure_aware_json(data: str = Form(...)):
    return StructureAwareRequest(**json.loads(data))

@router.post("/{dataset_id}/proportional" , summary="Upload a CSV and Anonymize using proportional")
async def anonymize_proportional(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
    config: ProportionalRequest = Depends(parse_proportional_json)
):
    """
    Upload a CSV file and initiate the Proportional anonymization pipeline via Celery.
    Upon completion, the original file is removed, and the dataset's record is updated with the secure file path.
    """
    return await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="proportional",
        params={"alpha": config.alpha},
        user=current_user
    )

@router.post("/{dataset_id}/structure-aware", summary="Upload a CSV and Anonymize using Structure-Aware")
async def anonymize_structure_aware(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
    config: StructureAwareRequest = Depends(parse_structure_aware_json)
):
    """
    Upload a CSV file and initiate the Structure Aware anonymization pipeline via Celery.
    Upon completion, the original file is removed, and the dataset's record is updated with the secure file path.
    """
    return await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="structure_aware",
        params={"p": config.p, "q": config.q},
        user=current_user
    )