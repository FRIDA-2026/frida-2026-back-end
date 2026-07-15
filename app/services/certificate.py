import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.certificate import Certificate, CertificateStatus, CertificateType
from app.models.dataset import Dataset
from app.services.certificate_pdf import generate_certificate_pdf
from app.services.hash import compute_sha256

logger = logging.getLogger(__name__)


async def generate_anonymization_certificate(db: AsyncSession, dataset_id: int) -> Certificate | None:
    """
    Issues the certificate attesting the anonymized file produced for a dataset.

    Returns None when there is nothing to attest — the dataset is gone or was
    never anonymized — since that is a fact about the dataset, not a failure.

    The caller owns the transaction: this flushes so constraint violations
    surface here, but never commits.
    """
    dataset = await db.get(Dataset, dataset_id)
    if dataset is None or not dataset.file_path:
        logger.info(f"Dataset {dataset_id}: no anonymized file to certify, skipping certificate")
        return None

    hash_sha256 = compute_sha256(dataset.file_path)

    # The model defaults these, but defaults only land on flush and the PDF needs
    # both values now. Generating them here keeps the document and the row
    # quoting the same identifier and the same instant.
    identifier = str(uuid.uuid4())
    executed_at = datetime.now(timezone.utc)

    # A failed render is a partial success, not a lost certificate: the hash is
    # what the record exists to prove, and the document can be reissued from it.
    # Anything else (hashing, the insert) leaves nothing worth recording and is
    # left to the caller.
    try:
        pdf_path = generate_certificate_pdf(
            dataset_name=dataset.title,
            algorithm=dataset.anonymization_algorithm,
            execution_timestamp=executed_at,
            hash_sha256=hash_sha256,
            certificate_identifier=identifier,
            output_path=str(settings.CERTIFICATES_DIR / f"certificate_{identifier}.pdf"),
        )
        status = CertificateStatus.COMPLETED
    except Exception as e:
        logger.error(
            f"Dataset {dataset_id}: certificate {identifier} rendered no PDF, "
            f"recording it as {CertificateStatus.FAILURE.value}: {e}",
            exc_info=True,
        )
        pdf_path = None
        status = CertificateStatus.FAILURE

    certificate = Certificate(
        certificate_type=CertificateType.ANONYMIZATION,
        dataset_id=dataset.id,
        dataset_name=dataset.title,
        algorithm=dataset.anonymization_algorithm,
        execution_timestamp=executed_at,
        status=status,
        hash_sha256=hash_sha256,
        certificate_identifier=identifier,
        pdf_path=pdf_path,
        owner_user_id=dataset.uploaded_by_user_id,
    )
    db.add(certificate)
    await db.flush()

    logger.info(
        f"Dataset {dataset_id}: certificate {identifier} issued "
        f"[status={status.value}, hash={hash_sha256[:12]}...]"
    )

    return certificate
