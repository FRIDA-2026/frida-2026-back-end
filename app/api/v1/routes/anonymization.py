from fastapi import APIRouter

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.services import AnonymizationServiceDep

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
    return service.get_algorithms()

@router.post("/anon/config")
async def anonymization_config(
    request: AnonymizationConfigRequest,
    current_user: CurrentUser,
    service: AnonymizationServiceDep
):
    service.validate_config(request.columns, request.algorithm, request.params)
    return {"message": "Configuration is valid."}

#TODO - Implement Integration with celery , file upload and file persistency
@router.post("/{dataset_id}/anonymize/proportional" , 
            summary="Anonymize dataset using proportional masking",
            description="Applies a proportional masking strategy to specific columns of a dataset.")
async def anonymize_proportional(
    dataset_id: int,
    request: ProportionalRequest,
    current_user: CurrentUser,
    service: AnonymizationServiceDep
):
    return await service.anonymize(
        dataset_id,
        columns=request.columns,
        method="proportional",
        params={"alpha": request.alpha},
        user=current_user
    )
 
#TODO - Implement Integration with celery, file upload and file persistency
@router.post("/{dataset_id}/anonymize/structure-aware" ,
            summary="Anonymize dataset using struct aware masking",
            description="Applies a struct aware masking strategy to specific columns of a dataset.")
async def anonymize_structure_aware(
    dataset_id: int,
    request: StructureAwareRequest,
    current_user: CurrentUser,
    service: AnonymizationServiceDep
):
    return await service.anonymize(
        dataset_id,
        columns=request.columns,
        method="structure_aware",
        params={"p": request.p, "q": request.q},
        user=current_user
    )