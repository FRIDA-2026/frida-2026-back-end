import logging
import os
import uuid
from datetime import datetime, timezone

import anyio

from app.core.config import settings
from app.core.exceptions import EntityNotFoundException, PermissionDeniedException
from app.models.certificate import Certificate, CertificateStatus, CertificateType
from app.models.dataset import Dataset
from app.models.user import UserRole
from app.repositories.certificate import CertificateRepository
from app.schemas.certificate import CertificateResponse
from app.schemas.pagination import PaginatedResponse, QueryOptions
from app.services.certificate_pdf import (
    generate_certificate_pdf,
    generate_deletion_certificate_pdf,
)
from app.services.hash import compute_deletion_hash, compute_sha256
from app.repositories.dataset import DatasetRepository
from app.schemas.certificate import (
    CertificateSummaryResponse,
    DatasetCertificatesResponse,
)

logger = logging.getLogger(__name__)


class CertificateService:
    # The status the deletion hash is computed over. It has to be a stable value:
    # the certificate's own status is only known after the PDF is rendered and may
    # end up FAILURE, which would leave the digest impossible to reproduce.
    DELETION_STATUS = "DELETED"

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
            raise EntityNotFoundException("Certificate")

        is_owner = cert.owner_user_id == current_user.id
        is_admin = current_user.role == UserRole.ADMIN

        if not (is_owner or is_admin):
            raise PermissionDeniedException(
                "You do not have permission to access this certificate."
            )

        return CertificateResponse.model_validate(cert)

    async def download_certificate(self, certificate_id: int, current_user) -> str:
        cert = await self.repository.get_by_id_with_dataset(certificate_id)

        if not cert:
            raise EntityNotFoundException("Certificate")

        is_owner = cert.owner_user_id == current_user.id
        is_admin = current_user.role == UserRole.ADMIN

        if not (is_owner or is_admin):
            raise PermissionDeniedException(
                "You do not have permission to access this certificate."
            )

        if not cert.pdf_path or not os.path.exists(cert.pdf_path):
            raise EntityNotFoundException("PDF file not generated yet or is missing.")

        return cert.pdf_path

    async def generate_deletion_certificate(
        self,
        *,
        dataset_id: int,
        dataset_name: str,
        owner_user_id: int,
        deletion_timestamp: datetime | None = None,
    ) -> Certificate:
        """
        Issues the certificate attesting that a dataset was permanently deleted.

        Everything it attests arrives as arguments rather than being looked up:
        by the time this runs the dataset row is gone, so there is nothing left to
        read. For the same reason the record holds no ``dataset_id``, the foreign
        key would point at a row that no longer exists and Postgres rejects the
        insert. The id survives on the PDF, where a verifier needs it to recompute
        the hash.

        ``deletion_timestamp`` must be timezone-aware, and deliberately is not
        normalised here: turning a naive value into UTC means guessing which zone
        it came from, and a wrong guess bakes the wrong instant into the hash
        while the certificate still looks valid. Rejecting it keeps the failure
        visible instead of silently certifying the wrong moment.

        The caller owns the transaction: the repository flushes so constraint
        violations surface here, but nothing commits.
        """
        deleted_at = deletion_timestamp or datetime.now(timezone.utc)
        identifier = str(uuid.uuid4())

        hash_sha256 = compute_deletion_hash(
            dataset_id, deleted_at, self.DELETION_STATUS
        )

        pdf_path, status = await self._render_deletion_pdf(
            dataset_id=dataset_id,
            dataset_name=dataset_name,
            deleted_at=deleted_at,
            hash_sha256=hash_sha256,
            identifier=identifier,
        )

        certificate = await self.repository.create(
            {
                "certificate_type": CertificateType.DELETION,
                "dataset_id": None,
                "dataset_name": dataset_name,
                "algorithm": None,
                "execution_timestamp": deleted_at,
                "status": status,
                "hash_sha256": hash_sha256,
                "certificate_identifier": identifier,
                "pdf_path": pdf_path,
                "owner_user_id": owner_user_id,
            }
        )

        logger.info(
            f"Dataset {dataset_id}: deletion certificate {identifier} issued "
            f"[status={status.value}, hash={hash_sha256[:12]}...]"
        )

        return certificate

    async def _render_deletion_pdf(
        self,
        *,
        dataset_id: int,
        dataset_name: str,
        deleted_at: datetime,
        hash_sha256: str,
        identifier: str,
    ) -> tuple[str | None, CertificateStatus]:
        """
        Renders the deletion document, returning its path and the status to record.

        A failed render is a partial success. The
        hash is the proof the deletion happened, and losing it because a PDF could
        not be written would be the worse outcome.
        """
        output_path = str(
            settings.CERTIFICATES_DIR / f"deletion_certificate_{identifier}.pdf"
        )
        try:
            # Rendering writes a file, so it runs off the loop: this is called from
            # the request that deleted the dataset, and blocking here would stall
            # every other request the process is serving.
            pdf_path = await anyio.to_thread.run_sync(
                lambda: generate_deletion_certificate_pdf(
                    dataset_id=dataset_id,
                    dataset_name=dataset_name,
                    deletion_timestamp=deleted_at,
                    status=self.DELETION_STATUS,
                    hash_sha256=hash_sha256,
                    certificate_identifier=identifier,
                    output_path=output_path,
                )
            )
            return pdf_path, CertificateStatus.COMPLETED
        except Exception as e:
            logger.error(
                f"Dataset {dataset_id}: deletion certificate {identifier} rendered no PDF, "
                f"recording it as {CertificateStatus.FAILURE.value}: {e}",
                exc_info=True,
            )
            return None, CertificateStatus.FAILURE

    async def list_certificates_grouped_by_dataset(
        self, options: QueryOptions, current_user, dataset_repository: DatasetRepository
    ) -> PaginatedResponse[DatasetCertificatesResponse]:

        # 1. Extract frontend parameters and remove them from options to avoid breaking the database query
        dataset_name_filter = options.filters.pop("dataset_name", None)

        sort_field = options.sort_by or "dataset_name"
        # Since we strictly normalize 'order' to Literal['asc', 'desc'] in the route, we just check for "desc"
        is_desc = options.order == "desc"

        # Note: We fetch all certificates. The underlying repository method
        # deliberately ignores limit/offset/sort_by to allow our in-memory grouping below.
        all_certificates = await self.repository.list_all_certificates_by_user(
            options, current_user.id
        )

        groups = {}
        dataset_ids_to_fetch = set()

        # 3. Group certificates (collision-safe system)
        for cert in all_certificates:
            if cert.dataset_id:
                group_key = cert.dataset_id
            else:
                idx = 0
                while True:
                    group_key = f"orphan:{cert.dataset_name}:{idx}"
                    if group_key not in groups:
                        break

                    slot_key = (
                        "anonymization_certificate"
                        if cert.certificate_type == CertificateType.ANONYMIZATION
                        else "deletion_certificate"
                    )
                    if groups[group_key][slot_key] is not None:
                        idx += 1
                    else:
                        break

            if group_key not in groups:
                groups[group_key] = {
                    "dataset_id": cert.dataset_id,
                    "dataset_name": cert.dataset_name,
                    "dataset_keywords": [],
                    "dataset_algorithm": cert.algorithm,
                    "anonymization_certificate": None,
                    "deletion_certificate": None,
                }
                if cert.dataset_id:
                    dataset_ids_to_fetch.add(cert.dataset_id)
            else:
                if not groups[group_key]["dataset_algorithm"] and cert.algorithm:
                    groups[group_key]["dataset_algorithm"] = cert.algorithm

            summary = CertificateSummaryResponse.model_validate(cert)

            if cert.certificate_type == CertificateType.ANONYMIZATION:
                groups[group_key]["anonymization_certificate"] = summary
            elif cert.certificate_type == CertificateType.DELETION:
                groups[group_key]["deletion_certificate"] = summary

        # 4. Batch-fetch datasets
        if dataset_ids_to_fetch:
            datasets = await dataset_repository.get_datasets_by_ids(
                list(dataset_ids_to_fetch)
            )
            dataset_map = {ds.id: ds for ds in datasets}

            for key, group in groups.items():
                if group["dataset_id"] and group["dataset_id"] in dataset_map:
                    ds = dataset_map[group["dataset_id"]]
                    group["dataset_keywords"] = ds.keywords if ds.keywords else []
                    group["dataset_algorithm"] = ds.anonymization_algorithm

        # 5. In-memory filtering (partial search for the frontend)
        grouped_list = list(groups.values())
        if dataset_name_filter:
            search_term = dataset_name_filter.lower()
            grouped_list = [
                g for g in grouped_list if search_term in g["dataset_name"].lower()
            ]

        # 6. Dynamic in-memory sorting
        def sort_key(group):
            if sort_field == "execution_timestamp":
                cert = (
                    group["anonymization_certificate"] or group["deletion_certificate"]
                )
                if not cert:
                    logger.warning(
                        f"Group '{group.get('dataset_name')}' has no certificates. "
                        "Falling back to min datetime for execution_timestamp sort."
                    )
                    return datetime.min.replace(tzinfo=timezone.utc)
                return cert.execution_timestamp

            val = group.get(sort_field, group.get("dataset_name"))
            return str(val).lower() if val else ""

        grouped_list.sort(key=sort_key, reverse=is_desc)

        # 7. Final pagination based on the processed order
        total = len(grouped_list)
        paginated_items = grouped_list[options.offset : options.offset + options.limit]

        response_items = [
            DatasetCertificatesResponse.model_validate(item) for item in paginated_items
        ]

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=response_items,
        )
