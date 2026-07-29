from fastapi import APIRouter, UploadFile
from fastapi import File, Depends

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.services import AnonymizationServiceDep
from app.schemas.anonymization import (
    ProportionalRequest,
    StructureAwareRequest,
    AnonymizationConfigRequest,
    KAnonymityRequest,
    DifferentialPrivacyRequest,
)

router = APIRouter()


@router.get("/algorithms")
async def list_algorithms(current_user: CurrentUser, service: AnonymizationServiceDep):
    """
    Returns the available anon methods along with their required parameters.
    """
    return service.get_algorithms()


@router.post("/anon/config")
async def anonymization_config(
    request: AnonymizationConfigRequest,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
):
    """
    Validate if the provided columns and parameters are compatible with the selected algorithm.
    """
    service.validate_config(request.columns, request.algorithm, request.params)
    return {"message": "Configuration is valid."}


@router.post(
    "/{dataset_id}/proportional",
    summary="Upload a CSV and Anonymize using proportional",
)
async def anonymize_proportional(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
    config: ProportionalRequest = Depends(ProportionalRequest.as_form),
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
        user=current_user,
    )


@router.post(
    "/{dataset_id}/structure-aware",
    summary="Upload a CSV and Anonymize using Structure-Aware",
)
async def anonymize_structure_aware(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
    config: StructureAwareRequest = Depends(StructureAwareRequest.as_form),
):
    """
    Upload a CSV file and initiate the Structure aware anonymization pipeline via Celery.
    Upon completion, the original file is removed, and the dataset's record is updated with the secure file path.
    """
    return await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="structure_aware",
        params={"p": config.p, "q": config.q},
        user=current_user,
    )


@router.post(
    "/{dataset_id}/k-anonymity", summary="Upload a CSV and anonymize using k-Anonymity"
)
async def anonymize_k_anonymity(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
    config: KAnonymityRequest = Depends(KAnonymityRequest.as_form),
):
    """
    Upload a CSV and run true k-Anonymity via the Celery pipeline.

    The selected columns are treated as quasi-identifiers (QI). Every distinct
    combination of QI values must appear in at least k rows; combinations
    that appear fewer times have all their QI columns suppressed.

    Unlike the column-level strategies, this loads the full DataFrame into
    memory so that tuple frequencies can be computed globally. Large files are
    automatically routed to the large_datasets Celery queue.
    """
    return await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="k_anonymity",
        params={"k": config.k},
        user=current_user,
    )


@router.post(
    "/{dataset_id}/differential-privacy",
    summary="Upload a CSV and anonymize using Differential Privacy",
)
async def anonymize_differential_privacy(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
    config: DifferentialPrivacyRequest = Depends(DifferentialPrivacyRequest.as_form),
):
    """
    Upload a CSV and apply Differential Privacy.

    Numerical columns receive Laplace noise scaled by (range) / epsilon (clamped
    to the range, rounded to 2 decimals); categorical columns are perturbed via
    randomised response. Lower epsilon means stronger privacy and more noise.

    Optionally pass public, data-independent `bounds` per numeric column (JSON,
    e.g. `{"age": [0, 120]}`) so the Laplace sensitivity does not depend on the
    private data. When omitted, sensitivity falls back to the observed min/max,
    which is a heuristic without a formal DP guarantee.

    Small files are masked in memory; files at or above the large-dataset
    threshold are processed in two streaming passes (gather global stats, then
    perturb batch by batch) so the whole file never has to be loaded into memory.
    """
    return await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="differential_privacy",
        params={"epsilon": config.epsilon, "bounds": config.bounds},
        user=current_user,
    )
