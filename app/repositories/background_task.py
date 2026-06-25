from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional

from app.repositories.base_repository import BaseRepository
from app.models.background_task import BackgroundTask


class BackgroundTaskRepository(BaseRepository[BackgroundTask]):
    def __init__(self, db: AsyncSession):
        super().__init__(db, BackgroundTask)

    async def get_by_task_id(self, task_id: str) -> Optional[BackgroundTask]:
        """
        Retrieve a BackgroundTask by its Celery task ID.
        """
        query = select(BackgroundTask).where(BackgroundTask.task_id == task_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()