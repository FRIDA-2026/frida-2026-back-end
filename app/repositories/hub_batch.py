
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.models.hub_job import HubBatch, HubBatchStatus, HubJob, HubJobStatus
from app.repositories.base_repository import BaseRepository


class HubBatchRepository(BaseRepository[HubBatch]):
    def __init__(self, db):
        super().__init__(db, HubBatch)

    async def get_by_id_with_job(self, batch_id: int) -> HubBatch | None:
        result = await self.db.execute(
            select(HubBatch).options(joinedload(HubBatch.job)).where(HubBatch.id == batch_id)
        )
        return result.scalar_one_or_none()

    async def get_batches_by_job(self, job_id: int) -> list[HubBatch]:
        result = await self.db.execute(
            select(HubBatch).where(HubBatch.job_id == job_id).order_by(HubBatch.sequence_number)
        )
        return list(result.scalars().all())

    async def get_assigned_batch(self, peer_id: int) -> HubBatch | None:
        result = await self.db.execute(
            select(HubBatch)
            .options(joinedload(HubBatch.job))
            .where(HubBatch.assigned_peer_id == peer_id)
            .where(HubBatch.status == HubBatchStatus.ASSIGNED)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_expired_assigned_batches(self) -> list[HubBatch]:
        result = await self.db.execute(
            select(HubBatch)
            .options(joinedload(HubBatch.job))
            .where(HubBatch.status == HubBatchStatus.ASSIGNED)
            .where(HubBatch.assigned_at.isnot(None))
        )
        now = datetime.now(UTC)
        return [
            batch
            for batch in result.scalars().all()
            if (now - batch.assigned_at).total_seconds() > batch.job.lease_seconds
        ]

    async def acquire_next_pending_batch(self) -> HubBatch | None:
        result = await self.db.execute(
            select(HubBatch)
            .join(HubJob)
            .options(joinedload(HubBatch.job))
            .where(HubBatch.status == HubBatchStatus.PENDING)
            .where(HubJob.status == HubJobStatus.PROCESSING)
            .order_by(HubBatch.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        return result.scalar_one_or_none()
