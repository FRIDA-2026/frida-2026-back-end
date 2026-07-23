import os
from typing import Optional, Annotated

from fastapi import APIRouter, Query, Depends
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.api.v1.dependencies.services import CertificateServiceDep
from app.api.v1.dependencies.database import get_db

from app.schemas.certificate import CertificateResponse, DatasetCertificatesResponse
from app.schemas.pagination import PaginatedResponse
from app.repositories.dataset import DatasetRepository

router = APIRouter()

# --- Helper function for Repository Dependency Injection ---
def get_dataset_repository(db: AsyncSession = Depends(get_db)) -> DatasetRepository:
    return DatasetRepository(db)

DatasetRepositoryDep = Annotated[DatasetRepository, Depends(get_dataset_repository)]

@router.get(
    "/",
    response_model=PaginatedResponse[CertificateResponse],
    summary="List my certificates",
)
async def list_certificates(
    current_user: CurrentUser,
    certificate_service: CertificateServiceDep,
    query_options: QueryParamsDep,
    page: int = Query(1, ge=1, description="Page number"),
    # The parameters below are here only for OpenAPI/Swagger documentation.
    # QueryParamsDep automatically captures all of them and stores them in query_options.filters.
    certificate_type: Optional[str] = Query(None, description="Filter by type (ANONYMIZATION or DELETION)"),
    dataset_name: Optional[str] = Query(None, description="Search by dataset name"),
    algorithm: Optional[str] = Query(None, description="Filter by anonymization algorithm"),
):
    query_options.filters.pop("page", None)
    # Convert page number to offset for pagination
    query_options.offset = (page - 1) * query_options.limit

    return await certificate_service.list_certificates_by_user(query_options, current_user)


@router.get(
    "/by-dataset",
    response_model=PaginatedResponse[DatasetCertificatesResponse],
    summary="List certificates grouped by dataset",
)
async def list_certificates_by_dataset(
    current_user: CurrentUser,
    certificate_service: CertificateServiceDep,
    query_options: QueryParamsDep,
    dataset_repo: DatasetRepositoryDep,
    page: int = Query(1, ge=1, description="Page number"),
    # The parameters below are here only for OpenAPI/Swagger documentation.
    # QueryParamsDep automatically captures all of them and stores them in query_options.filters.
    dataset_name: Optional[str] = Query(None, description="Filter by dataset name (partial match)"),
    order_by: Optional[str] = Query(None, description="Sort field"),
    order: Optional[str] = Query(None, description="asc or desc")
):
    """
    Returns certificates grouped by dataset.
    This endpoint supports grouping orphan certificates (deleted datasets) 
    and handles in-memory pagination to ensure consistent group sizes.
    """
    query_options.filters.pop("page", None)
    query_options.offset = (page - 1) * query_options.limit

    # Frontend compatibility: move 'order_by' from column filters to the proper sorting field.
    if "order_by" in query_options.filters:
        raw_sort = str(query_options.filters.pop("order_by")).strip().lower()
        query_options.sort_by = raw_sort
        
    if "order" in query_options.filters:
        # Normalizes to lowercase and guarantees Literal['asc', 'desc']
        raw_order = str(query_options.filters.pop("order")).strip().lower()
        query_options.order = "desc" if raw_order == "desc" else "asc"

    return await certificate_service.list_certificates_grouped_by_dataset(query_options, current_user, dataset_repo)


@router.get(
    "/{certificate_id}",
    response_model=CertificateResponse,
    summary="Get certificate metadata",
)
async def get_certificate(
    current_user: CurrentUser,
    certificate_id: int,
    certificate_service: CertificateServiceDep,
):
    return await certificate_service.get_certificate(certificate_id, current_user)


@router.get("/{certificate_id}/download", summary="Download PDF certificate")
async def download_certificate(
    current_user: CurrentUser,
    certificate_id: int,
    certificate_service: CertificateServiceDep,
):
    pdf_path = await certificate_service.download_certificate(certificate_id, current_user)

    filename = os.path.basename(pdf_path)

    return FileResponse(path=pdf_path, media_type="application/pdf", filename=filename)