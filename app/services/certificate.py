import logging
import os
import uuid
from datetime import datetime, timezone

import anyio
from fastapi import HTTPException, status

from app.core.config import settings
from app.models.certificate import Certificate, CertificateStatus, CertificateType
from app.models.dataset import Dataset
from app.models.user import UserRole
from app.repositories.certificate import CertificateRepository
from app.schemas.certificate import CertificateResponse
from app.schemas.pagination import PaginatedResponse, QueryOptions
from app.services.certificate_pdf import generate_certificate_pdf
from app.services.hash import compute_sha256

logger = logging.getLogger(__name__)


class CertificateService:

    def __init__(self, repository: CertificateRepository):
        self.repository = repository

    async def generate_anonymization_certificate(
        self, dataset_id: int
    ) -> Certificate | None:
        """
        Issues the certificate attesting the anonymized file produced for a dataset.

        Returns None when there is nothing to attest — the dataset is gone or was
        never anonymized — since that is a fact about the dataset, not a failure.

        The caller owns the transaction: the repository flushes so constraint
        violations surface here, but nothing commits.
        """
        dataset = await self.repository.get_dataset_including_deleted(dataset_id)
        if dataset is None or not dataset.file_path:
            logger.info(
                f"Dataset {dataset_id}: no anonymized file to certify, skipping certificate"
            )
            return None

        # Hashing streams the whole file, so it runs off the loop: a route calling
        # this service would otherwise stall every request it serves while a
        # multi-GB dataset is read.
        hash_sha256 = await anyio.to_thread.run_sync(compute_sha256, dataset.file_path)

        # The model defaults these, but defaults only land on flush and the PDF needs
        # both values now. Generating them here keeps the document and the row
        # quoting the same identifier and the same instant.
        identifier = str(uuid.uuid4())
        executed_at = datetime.now(timezone.utc)

        pdf_path, cert_status = self._render_pdf(
            dataset, dataset_id, identifier, executed_at, hash_sha256
        )

        certificate = await self.repository.create(
            {
                "certificate_type": CertificateType.ANONYMIZATION,
                "dataset_id": dataset.id,
                "dataset_name": dataset.title,
                "algorithm": dataset.anonymization_algorithm,
                "execution_timestamp": executed_at,
                "status": cert_status,
                "hash_sha256": hash_sha256,
                "certificate_identifier": identifier,
                "pdf_path": pdf_path,
                "owner_user_id": dataset.uploaded_by_user_id,
            }
        )

        logger.info(
            f"Dataset {dataset_id}: certificate {identifier} issued "
            f"[status={cert_status.value}, hash={hash_sha256[:12]}...]"
        )

        return certificate

    @staticmethod
    def _render_pdf(
        dataset: Dataset,
        dataset_id: int,
        identifier: str,
        executed_at: datetime,
        hash_sha256: str,
    ) -> tuple[str | None, CertificateStatus]:
        """
        Renders the certificate document, returning its path and the status the
        record should carry.

        A failed render is a partial success, not a lost certificate: the hash is
        what the record exists to prove, and the document can be reissued from it.
        Anything else (hashing, the insert) leaves nothing worth recording and is
        left to the caller.
        """
        try:
            pdf_path = generate_certificate_pdf(
                dataset_name=dataset.title,
                algorithm=dataset.anonymization_algorithm,
                execution_timestamp=executed_at,
                hash_sha256=hash_sha256,
                certificate_identifier=identifier,
                output_path=str(
                    settings.CERTIFICATES_DIR / f"certificate_{identifier}.pdf"
                ),
            )
            return pdf_path, CertificateStatus.COMPLETED
        except Exception as e:
            logger.error(
                f"Dataset {dataset_id}: certificate {identifier} rendered no PDF, "
                f"recording it as {CertificateStatus.FAILURE.value}: {e}",
                exc_info=True,
            )
            return None, CertificateStatus.FAILURE

    # ==========================================
    # ROTAS DE LEITURA E DOWNLOAD (Adicionadas)
    # ==========================================

    async def list_certificates_by_user(
        self, options: QueryOptions, current_user
    ) -> PaginatedResponse[CertificateResponse]:
        total, items = await self.repository.list_certificates_by_user(
            options, current_user.id
        )

        response_items = [CertificateResponse.model_validate(item) for item in items]

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=response_items,
        )

    async def get_certificate(
        self, certificate_id: int, current_user
    ) -> CertificateResponse:
        cert = await self.repository.get_by_id_with_dataset(certificate_id)

        if not cert:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Certificate not found"
            )

        is_owner = cert.owner_user_id == current_user.id
        is_admin = current_user.role == UserRole.ADMIN

        if not (is_owner or is_admin):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this certificate.",
            )

        return CertificateResponse.model_validate(cert)

    async def download_certificate(self, certificate_id: int, current_user) -> str:
        cert = await self.repository.get_by_id_with_dataset(certificate_id)

        if not cert:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Certificate not found"
            )

        is_owner = cert.owner_user_id == current_user.id
        is_admin = current_user.role == UserRole.ADMIN

        if not (is_owner or is_admin):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this certificate.",
            )

        if not cert.pdf_path or not os.path.exists(cert.pdf_path):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="PDF file not generated yet or is missing.",
            )

        return cert.pdf_path
