from fastapi import APIRouter, Depends, File, UploadFile

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.services import HubJobServiceDep
from app.schemas.common import GenericMessage
from app.schemas.hub_job import HubJobCreateRequest, HubJobResponse

router = APIRouter()


@router.post("/", response_model=HubJobResponse, summary="Submit a hub anonymization job")
async def create_hub_job(
    current_user: CurrentUser,
    service: HubJobServiceDep,
    file: UploadFile = File(...),
    config: HubJobCreateRequest = Depends(HubJobCreateRequest.as_form),
):
    """Upload a CSV and start a peer-routed anonymization job."""
    return await service.create_job(
        file=file,
        dataset_id=config.dataset_id,
        columns=config.columns,
        method=config.algorithm,
        params=config.params,
        constraints=config.constraints.model_dump(exclude_none=True),
        current_user=current_user,
    )


@router.post("/{job_id}/accept", response_model=HubJobResponse, summary="Accept a completed hub job")
async def accept_hub_job(
    job_id: int,
    current_user: CurrentUser,
    service: HubJobServiceDep,
):
    """Owner accepts the bound result. Deletes raw batch data and issues a certificate."""
    return await service.accept_job(job_id, current_user)


@router.post("/{job_id}/cancel", response_model=GenericMessage, summary="Cancel a pending or processing hub job")
async def cancel_hub_job(
    job_id: int,
    current_user: CurrentUser,
    service: HubJobServiceDep,
):
    """Owner cancels a pending or processing job and cleans up raw batch data."""
    await service.cancel_job(job_id, current_user)
    return GenericMessage(message="Hub job cancelled")


@router.post("/{job_id}/discard", response_model=GenericMessage, summary="Discard a hub job result")
async def discard_hub_job(
    job_id: int,
    current_user: CurrentUser,
    service: HubJobServiceDep,
):
    """Owner discards the bound result. Deletes output and resets the dataset."""
    await service.discard_job(job_id, current_user)
    return GenericMessage(message="Hub job discarded")
