import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import joinedload

from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.database import SyncSessionLocal
from app.core.encryption import destroy_key_sync, get_key_sync
from app.core.exceptions import FileNotFoundException
from app.models.hub_job import HubBatch, HubBatchStatus, HubJob, HubJobStatus
from app.repositories.background_task import BackgroundTaskRepository
from app.repositories.dataset import DatasetRepository
from app.repositories.hub_batch import HubBatchRepository
from app.repositories.hub_job import HubJobRepository
from app.services.dataset import DatasetService
from app.services.hub_job import HubJobService
from app.tasks.dataset import _iter_decrypted_batches

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="app.tasks.hub_job.split_batches")
def hub_split_batches_task(
    self,
    job_id: int,
    temp_path: str,
    encryption_token: str,
    file_size_mb: float,
):
    try:
        _update_job_status(job_id, HubJobStatus.PROCESSING.value, progress=10, stage="splitting")

        if not os.path.exists(temp_path):
            raise FileNotFoundException(f"Encrypted temp file not found: {temp_path}")

        key = get_key_sync(encryption_token)
        job_dir = settings.TEMP_DIR / "hub_jobs" / str(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)

        with SyncSessionLocal() as db:
            job = db.get(HubJob, job_id)
            if not job:
                raise FileNotFoundException(f"Hub job {job_id} not found")

            sequence = 0
            for _header, batch_df in _iter_decrypted_batches(temp_path, key, columns=[], normalize_nulls=False):
                sequence += 1
                if batch_df is None:
                    continue
                batch_path = job_dir / f"batch_{sequence:06d}.csv"
                batch_df.write_csv(batch_path, include_header=True)
                batch = HubBatch(
                    job_id=job_id,
                    sequence_number=sequence,
                    status=HubBatchStatus.PENDING,
                    raw_file_path=str(batch_path),
                )
                db.add(batch)

            job.total_batches = sequence
            job.status = HubJobStatus.PROCESSING
            db.commit()

        _update_job_status(job_id, HubJobStatus.PROCESSING.value, progress=100, stage="waiting_for_peers")

    except Exception as e:
        logger.error(f"Hub job {job_id}: failed to split batches: {e}", exc_info=True)
        _update_job_status(job_id, HubJobStatus.FAILED.value, error_message=str(e))
        raise
    finally:
        destroy_key_sync(encryption_token)
        if os.path.exists(temp_path):
            os.remove(temp_path)


def _update_job_status(
    job_id: int,
    status: str,
    progress: int | None = None,
    stage: str | None = None,
    error_message: str | None = None,
) -> None:
    try:
        with SyncSessionLocal() as db:
            job = db.get(HubJob, job_id)
            if job is None:
                return

            job.status = status
            meta = dict(job.meta_data or {})
            if progress is not None:
                meta["progress"] = progress
            if stage is not None:
                meta["stage"] = stage
            if error_message is not None:
                meta["error_message"] = error_message
            job.meta_data = meta
            db.commit()
    except Exception as e:
        logger.warning(f"Failed to update hub job {job_id} status to {status}: {e}")


@celery_app.task(name="app.tasks.hub_job.auto_accept")
def hub_auto_accept_task() -> None:
    """Auto-accept hub jobs that have been awaiting acceptance for more than 7 days."""
    try:
        asyncio.run(_auto_accept_expired_jobs())
    except Exception as e:
        logger.error(f"Hub auto-accept task failed: {e}", exc_info=True)


async def _auto_accept_expired_jobs() -> None:
    cutoff = datetime.now(UTC) - timedelta(days=7)
    engine = create_async_engine(settings.DATABASE_URI)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            hub_job_repo = HubJobRepository(db)
            hub_batch_repo = HubBatchRepository(db)
            dataset_repo = DatasetRepository(db)
            task_repo = BackgroundTaskRepository(db)
            dataset_service = DatasetService(dataset_repo, task_repo)
            service = HubJobService(hub_job_repo, hub_batch_repo, dataset_service)

            result = await db.execute(
                select(HubJob)
                .options(joinedload(HubJob.dataset))
                .where(HubJob.status == HubJobStatus.AWAITING_ACCEPTANCE)
            )
            jobs = list(result.scalars().all())
            expired = []
            for job in jobs:
                published_at = job.dataset.published_at if job.dataset and job.dataset.is_published else None
                threshold = published_at if published_at is not None else (job.updated_at or job.created_at)
                if threshold < cutoff:
                    expired.append(job)

            logger.info(f"Auto-accepting {len(expired)} hub job(s) older than 7 days")
            for job in expired:
                try:
                    await service.auto_accept_job(job.id)
                except Exception as e:
                    logger.error(f"Auto-accept failed for hub job {job.id}: {e}", exc_info=True)
    finally:
        await engine.dispose()
