from sqlalchemy import select

from app.models.hub_job import HubJob
from app.repositories.base_repository import BaseRepository


class HubJobRepository(BaseRepository[HubJob]):
    def __init__(self, db):
        super().__init__(db, HubJob)

    async def get_by_dataset_id(self, dataset_id: int) -> HubJob | None:
        result = await self.db.execute(
            select(HubJob).where(HubJob.dataset_id == dataset_id).order_by(HubJob.id.desc()).limit(1)
        )
        return result.scalar_one_or_none()
