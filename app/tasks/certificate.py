import asyncio
import logging
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.celery_app import celery_app
from app.core.config import settings
from app.models.certificate import Certificate, CertificateStatus, CertificateType
from app.models.user import User
from app.repositories.certificate import CertificateRepository
from app.services.certificate import CertificateService
from app.services.email import EmailService

logger = logging.getLogger(__name__)

EMAIL_QUEUE = "notifications"


def generate_certificate_for_dataset(dataset_id: int) -> None:
    """
    Issues the anonymization certificate for a dataset that just finished
    processing. Never raises.

    Called from the anonymization worker once the dataset is already committed as
    PROCESSED, so there is no shared transaction left to roll back: a certificate
    that fails costs a certificate, never the anonymization the user waited for.
    """
    try:
        asyncio.run(_issue_certificate(dataset_id))
    except Exception as e:
        logger.error(
            f"Dataset {dataset_id}: certificate generation failed, anonymization is unaffected: {e}",
            exc_info=True,
        )


@celery_app.task(name="app.tasks.certificate.generate_certificate")
def generate_certificate_task(dataset_id: int) -> None:
    """Celery wrapper for generate_certificate_for_dataset."""
    generate_certificate_for_dataset(dataset_id)


async def _issue_certificate(dataset_id: int) -> None:
    """
    Runs the async certificate service from the sync worker.

    The engine is built here and disposed in the same breath, rather than reusing
    the application's global one: asyncio.run() closes its event loop on exit, and
    a pooled asyncpg connection outliving the loop it was opened on is a bug that
    only shows up under load. Nothing here outlives the loop.
    """
    engine = create_async_engine(settings.DATABASE_URI)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            service = CertificateService(CertificateRepository(db))
            certificate = await service.generate_anonymization_certificate(dataset_id)
            await db.commit()
    finally:
        await engine.dispose()

    # Queued only after the commit: the notification worker reads the row back,
    # and dispatching first is a race it would lose.
    _dispatch_certificate_email(certificate)


def _dispatch_certificate_email(certificate: Certificate | None) -> None:
    """Queues the owner's notification for a certificate that has a PDF to send."""
    if certificate is None or certificate.status != CertificateStatus.COMPLETED:
        return

    send_certificate_email_task.apply_async(args=[certificate.id], queue=EMAIL_QUEUE)


async def issue_deletion_certificate(
    db,
    *,
    dataset_id: int,
    dataset_name: str,
    owner_user_id: int,
    deletion_timestamp: datetime,
) -> None:
    """
    Issues the deletion certificate for a dataset that was just deleted, and
    queues the owner's notification. Never raises.

    Called from the request that performed the hard delete, after that delete is
    committed. Nothing here can undo it: the deletion is already durable, and a
    certificate that fails costs a certificate, never the deletion the user asked
    for. Everything the certificate attests is passed in, because the dataset row
    no longer exists to be read.
    """
    try:
        certificate = await _issue_deletion_certificate(
            db,
            dataset_id=dataset_id,
            dataset_name=dataset_name,
            owner_user_id=owner_user_id,
            deletion_timestamp=deletion_timestamp,
        )
        # Inside the guard on purpose: queuing reaches out to the broker, which is
        # one more thing that can be down, and a certificate already persisted is
        # not worth failing a completed deletion over.
        _dispatch_certificate_email(certificate)
    except Exception as e:
        logger.error(
            f"Dataset {dataset_id}: deletion certificate failed, the deletion itself is unaffected: {e}",
            exc_info=True,
        )


async def _issue_deletion_certificate(
    db,
    *,
    dataset_id: int,
    dataset_name: str,
    owner_user_id: int,
    deletion_timestamp: datetime,
) -> Certificate:
    """
    Persists the deletion certificate on the caller's session and commits it.

    The commit is separate from the one that deleted the dataset: that
    transaction is already closed, so this one can fail without touching it.
    """
    service = CertificateService(CertificateRepository(db))
    certificate = await service.generate_deletion_certificate(
        dataset_id=dataset_id,
        dataset_name=dataset_name,
        owner_user_id=owner_user_id,
        deletion_timestamp=deletion_timestamp,
    )
    await db.commit()
    return certificate


@celery_app.task(
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    name="app.tasks.certificate.send_certificate_email",
)
def send_certificate_email_task(self, certificate_id: int) -> None:
    """
    Delivers a finished certificate to its dataset's owner.

    Lives apart from the anonymization task on purpose: SMTP is network I/O that
    fails for a living, and retrying a delivery must never mean re-running an
    anonymization or holding one of its worker slots.
    """
    try:
        delivered = asyncio.run(_deliver_certificate_email(certificate_id))
    except Exception as exc:
        logger.error(
            f"Certificate {certificate_id}: notification errored, retrying: {exc}",
            exc_info=True,
        )
        raise self.retry(exc=exc) from exc

    # None means there was nothing to deliver; only an actual failure is retried.
    if delivered is False:
        logger.warning(f"Certificate {certificate_id}: notification not delivered, retrying")
        raise self.retry(exc=RuntimeError(f"Certificate {certificate_id}: email delivery failed"))


async def _deliver_certificate_email(certificate_id: int) -> bool | None:
    """
    Sends one certificate to its owner.

    Returns True once it is out, False when delivery failed and is worth another
    attempt, and None when there is nothing to deliver at all — an unconfigured
    mailer, a vanished certificate, or one that never produced a PDF are facts,
    not transient failures, and retrying them only buys noise.
    """
    if not EmailService._is_configured():
        logger.warning(f"Certificate {certificate_id}: email service not configured, skipping notification")
        return None

    engine = create_async_engine(settings.DATABASE_URI)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            certificate = await db.get(Certificate, certificate_id)
            if certificate is None or not certificate.pdf_path:
                logger.warning(f"Certificate {certificate_id}: no PDF on record, nothing to notify about")
                return None

            # Attaching reads the file, so a path pointing at nothing raises rather
            # than reports, and a PDF that is gone won't come back on a retry.
            if not Path(certificate.pdf_path).exists():
                logger.warning(
                    f"Certificate {certificate_id}: PDF missing at {certificate.pdf_path}, nothing to attach"
                )
                return None

            owner = await db.get(User, certificate.owner_user_id)
            if owner is None:
                logger.warning(f"Certificate {certificate_id}: owner is gone, nothing to notify")
                return None

            # Both certificate types share this task, its queue and its retries;
            # only the message differs, so the type is what selects it here.
            send = (
                EmailService.send_deletion_certificate_email
                if certificate.certificate_type == CertificateType.DELETION
                else EmailService.send_certificate_email
            )

            return await send(
                email_to=owner.email,
                first_name=owner.first_name,
                last_name=owner.last_name,
                dataset_name=certificate.dataset_name,
                pdf_path=certificate.pdf_path,
                certificate_identifier=certificate.certificate_identifier,
            )
    finally:
        await engine.dispose()
