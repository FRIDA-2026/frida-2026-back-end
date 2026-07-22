import os
from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.api.v1.dependencies.services import CertificateServiceDep

from app.schemas.certificate import CertificateResponse
from app.schemas.pagination import PaginatedResponse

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
    certificate_type: Optional[str] = Query(
        None, description="Filtra por tipo (ANONYMIZATION ou DELETION)"
    ),
    dataset_name: Optional[str] = Query(None, description="Busca por nome do dataset"),
    algorithm: Optional[str] = Query(
        None, description="Filtra por método de anonimização"
    ),
):
    query_options.filters.pop("page", None)
    # convert page number to offset for pagination
    query_options.offset = (page - 1) * query_options.limit

    return await certificate_service.list_certificates_by_user(
        query_options, current_user
    )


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

    pdf_path = await certificate_service.download_certificate(
        certificate_id, current_user
    )

    filename = os.path.basename(pdf_path)

    return FileResponse(path=pdf_path, media_type="application/pdf", filename=filename)
