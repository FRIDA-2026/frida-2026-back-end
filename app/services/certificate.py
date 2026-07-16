from fastapi import HTTPException, status
import os

from app.models.user import User
from app.schemas.pagination import QueryOptions, PaginatedResponse
from app.repositories.certificate import CertificateRepository

class CertificateService:
    def __init__(self, repository: CertificateRepository):
        self.repository = repository

    async def list_certificates(self, query_options: QueryOptions, current_user: User):
        # Injetamos a regra de segurança direto nos filtros do BaseRepository!
        query_options.filters["uploaded_by_user_id"] = current_user.id
        
        total, items = await self.repository.list(query_options)

        return PaginatedResponse(
            total=total,
            limit=query_options.limit,
            offset=query_options.offset,
            items=items
        )

    async def get_certificate(self, certificate_id: str, current_user: User):
        # Agora chamamos get_by_id (padrão do BaseRepository)
        certificate = await self.repository.get_by_id(certificate_id)

        if not certificate:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="Certificate not found"
            )

        # Validação de Segurança (Dono do Dataset)
        if certificate.dataset.uploaded_by_user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail="You do not have permission to access this certificate."
            )

        return certificate

    async def download_certificate(self, certificate_id: str, current_user: User):
        certificate = await self.get_certificate(certificate_id, current_user)

        if not certificate.pdf_path or not os.path.exists(certificate.pdf_path):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="PDF file not found or not yet generated"
            )

        filename = f"certificate_{certificate.certificate_identifier}.pdf"
        return certificate.pdf_path, filename