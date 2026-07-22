import os
from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.api.v1.dependencies.services import CertificateServiceDep

from app.schemas.certificate import CertificateResponse
from app.schemas.pagination import PaginatedResponse


from fastapi import Depends
from app.api.v1.dependencies.database import get_db
from app.repositories.dataset import DatasetRepository

from app.schemas.certificate import (
    CertificateResponse,
    DatasetCertificatesResponse,
)

from sqlalchemy.ext.asyncio import AsyncSession


router = APIRouter()


@router.get(
    "/",
    response_model=PaginatedResponse[CertificateResponse],
    summary="List my certificates",
)
async def list_certificates(
    current_user: CurrentUser,
    certificate_service: CertificateServiceDep,
    query_options: QueryParamsDep,
    page: int = Query(1, ge=1, description="Número da página"),
    # The parameters below are here only for documentation in OpenAPI/Swagger.
    # QueryParamsDep automatically captures all of them and inserts them into query_options.filters.
    certificate_type: Optional[str] = Query(None, description="Filtra por tipo (ANONYMIZATION ou DELETION)"),
    dataset_name: Optional[str] = Query(None, description="Busca por nome do dataset"),
    algorithm: Optional[str] = Query(None, description="Filtra por método de anonimização"),
):
    query_options.filters.pop("page", None)
    # convert page number to offset for pagination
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
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1, description="Page number."),
    dataset_name: Optional[str] = Query(None, description="Search by dataset name."),
):
    """
    Returns the certificates grouped by dataset (with slots for anonymization and deletion), supporting orphan certificates and group-based pagination.
    """
    query_options.filters.pop("page", None)
    query_options.offset = (page - 1) * query_options.limit

    dataset_repo = DatasetRepository(db)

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



