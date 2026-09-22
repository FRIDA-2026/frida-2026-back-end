from unittest import result

from fastapi import APIRouter, Depends, File, UploadFile

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.services import AnonymizationServiceDep
from app.schemas.dataset.response import DatasetUploadedResponse
from app.schemas.anonymization import (
    AnonymizationAlgorithmResponse,
    AnonymizationConfigRequest,
    AnonymizeWithProfileRequest,
    DifferentialPrivacyRequest,
    KAnonymityRequest,
    ProportionalRequest,
    StructureAwareRequest,
    DFGaussRequest,
)
from app.schemas.common import GenericMessage
from app.schemas.dataset.response import DatasetUploadedResponse

router = APIRouter()


@router.post(
    "/{dataset_id}/upload",
    response_model=DatasetUploadedResponse,
    summary="Upload a file for two-phase anonymization",
)
async def upload_dataset(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
):
    """
    Two-phase pipeline step 1: upload a file and convert it to raw canonical
    Parquet. The dataset status goes to UPLOADED.

    Call one of the anonymization endpoints afterwards to run anonymization.
    """
    result = await service.upload_dataset(
        dataset_id=dataset_id,
        file=file,
        user=current_user,
    )
    return DatasetUploadedResponse(**result)


@router.get(
    "/algorithms",
    response_model=list[AnonymizationAlgorithmResponse],
    summary="List available anonymization algorithms",
)
async def list_algorithms(current_user: CurrentUser, service: AnonymizationServiceDep):
    """
    Returns the available anon methods along with their required parameters.
    """
    return [AnonymizationAlgorithmResponse(**algo) for algo in service.get_algorithms()]


@router.post("/anon/config", response_model=GenericMessage)
async def anonymization_config(
    request: AnonymizationConfigRequest, current_user: CurrentUser, service: AnonymizationServiceDep
):
    """
    Validate if the provided columns and parameters are compatible with the selected algorithm.
    """
    service.validate_config(request.columns, request.algorithm, request.params)
    return GenericMessage(message="Configuration is valid.")


@router.post(
    "/{dataset_id}/proportional",
    response_model=DatasetUploadedResponse,
    summary="Upload a CSV and Anonymize using proportional",
)
async def anonymize_proportional(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile | None = File(None),
    config: ProportionalRequest = Depends(ProportionalRequest.as_form),
):
    """
    Upload a CSV file and initiate the Proportional anonymization pipeline via Celery.
    Upon completion, the original file is removed, and the dataset's record is updated with the secure file path.
    """
    result = await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="proportional",
        params={"alpha": config.alpha},
        user=current_user,
    )
    return DatasetUploadedResponse(**result)


@router.post(
    "/{dataset_id}/structure-aware",
    response_model=DatasetUploadedResponse,
    summary="Upload a CSV and Anonymize using Structure-Aware",
)
async def anonymize_structure_aware(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile | None = File(None),
    config: StructureAwareRequest = Depends(StructureAwareRequest.as_form),
):
    """
    Upload a CSV file and initiate the Structure aware anonymization pipeline via Celery.
    Upon completion, the original file is removed, and the dataset's record is updated with the secure file path.
    """
    result = await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="structure_aware",
        params={"p": config.p, "q": config.q},
        user=current_user,
    )
    return DatasetUploadedResponse(**result)


@router.post(
    "/{dataset_id}/k-anonymity",
    response_model=DatasetUploadedResponse,
    summary="Upload a CSV and anonymize using k-Anonymity",
)
async def anonymize_k_anonymity(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile | None = File(None),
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
    result = await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="k_anonymity",
        params={"k": config.k},
        user=current_user,
    )
    return DatasetUploadedResponse(**result)


@router.post(
    "/{dataset_id}/differential-privacy",
    response_model=DatasetUploadedResponse,
    summary="Upload a CSV and anonymize using Differential Privacy",
)
async def anonymize_differential_privacy(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile | None = File(None),
    config: DifferentialPrivacyRequest = Depends(DifferentialPrivacyRequest.as_form),
):
    """
    Upload a CSV and apply Differential Privacy.

    Numerical columns receive Laplace noise scaled by (range) / epsilon (clamped
    to the range, rounded to 2 decimals); categorical columns are perturbed via
    randomised response. The allowed epsilon range is defined by the algorithm
    metadata and request validation. Lower epsilon means stronger privacy and
    more noise.

    Optionally pass public, data-independent `bounds` per numeric column (JSON,
    e.g. `{"age": [0, 120]}`) so the Laplace sensitivity does not depend on the
    private data. When omitted, sensitivity falls back to the observed min/max,
    which is a heuristic without a formal DP guarantee.

    Small files are masked in memory; files at or above the large-dataset
    threshold are processed in two streaming passes (gather global stats, then
    perturb batch by batch) so the whole file never has to be loaded into memory.
    """
    result = await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="differential_privacy",
        params={"epsilon": config.epsilon, "bounds": config.bounds},
        user=current_user,
    )
    return DatasetUploadedResponse(**result)


@router.post(
    "/{dataset_id}/anonymize-with-profile",
    response_model=DatasetUploadedResponse,
    summary="Anonymize using a Built-in Profile",
)
async def anonymize_with_profile(
    dataset_id: int, request: AnonymizeWithProfileRequest, current_user: CurrentUser, service: AnonymizationServiceDep
):
    """
    Anonymizes an UPLOADED dataset using a built-in privacy profile.
    The selected profile dictates the strategy (Differential Privacy) applied to all selected columns.
    """
    result = await service.submit_guided_anonymization(dataset_id, request, current_user)
    return DatasetUploadedResponse(**result)


@router.post(
    "/{dataset_id}/df-gauss",
    response_model=DatasetUploadedResponse,
    summary="Upload a CSV and anonymize using Gaussian Differential Privacy",
)
async def anonymize_df_gauss(
    dataset_id: int,
    current_user: CurrentUser,
    service: AnonymizationServiceDep,
    file: UploadFile | None = File(None),
    config: DFGaussRequest = Depends(DFGaussRequest.as_form),
):
    """
    Upload a CSV and apply Gaussian Differential Privacy.
    Numerical columns receive N(0, sigma^2) noise; categorical columns are perturbed via randomised response.
    Small files are masked in memory; files at or above the large-dataset threshold are processed in two streaming passes.
    """
    result = await service.submit_anonymization(
        dataset_id=dataset_id,
        file=file,
        columns=config.columns,
        method="df_gauss",
        params={"epsilon": config.epsilon, "delta": config.delta, "bounds": config.bounds},
        user=current_user,
    )
    return DatasetUploadedResponse(**result)