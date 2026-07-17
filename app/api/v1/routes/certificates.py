import os
from fastapi import APIRouter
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
):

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
