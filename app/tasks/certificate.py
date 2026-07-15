import asyncio
import logging

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.services.certificate import generate_anonymization_certificate

logger = logging.getLogger(__name__)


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
            f"Dataset {dataset_id}: certificate generation failed, "
            f"anonymization is unaffected: {e}",
            exc_info=True,
        )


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
            await generate_anonymization_certificate(db, dataset_id)
            await db.commit()
    finally:
        await engine.dispose()
