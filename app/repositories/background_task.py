from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.background_task import BackgroundTask, TaskStatus, TaskType
from app.repositories.base_repository import BaseRepository


class BackgroundTaskRepository(BaseRepository[BackgroundTask]):
    def __init__(self, db: AsyncSession):
        super().__init__(db, BackgroundTask)

    async def get_by_task_id(self, task_id: str) -> BackgroundTask | None:
        """
        Retrieve a BackgroundTask by its Celery task ID.
        """
        query = select(BackgroundTask).where(BackgroundTask.task_id == task_id)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def get_active_by_dataset(self, dataset_id: int) -> BackgroundTask | None:
        """
        Retrieve the active (PENDING or PROCESSING) task for a dataset.
        Few tasks are ever active simultaneously, so filter in Python.
        """
        query = (
            select(BackgroundTask)
            .where(
                BackgroundTask.status.in_([TaskStatus.PENDING.value, TaskStatus.PROCESSING.value]),
                BackgroundTask.task_type == TaskType.ANONYMIZATION.value,
            )
            .order_by(BackgroundTask.created_at.desc())
        )
        result = await self.db.execute(query)
        for task in result.scalars():
            meta = task.meta_data or {}
            if meta.get("dataset_id") == dataset_id:
                return task
        return None

    async def get_latest_by_dataset(self, dataset_id: int) -> BackgroundTask | None:
        """
        Retrieve the most recently created task for a dataset, regardless of status.
        """
        query = (
            select(BackgroundTask)
            .where(BackgroundTask.task_type == TaskType.ANONYMIZATION.value)
            .order_by(BackgroundTask.created_at.desc())
            .limit(50)
        )
        result = await self.db.execute(query)
        for task in result.scalars():
            meta = task.meta_data or {}
            if meta.get("dataset_id") == dataset_id:
                return task
        return None

    async def get_latest_successful_by_dataset(self, dataset_id: int, operation: str) -> BackgroundTask | None:
        """Retrieve the latest successful task for a dataset operation."""
        query = (
            select(BackgroundTask)
            .where(BackgroundTask.task_type == TaskType.ANONYMIZATION.value)
            .where(BackgroundTask.status == TaskStatus.SUCCESS.value)
            .where(BackgroundTask.meta_data["dataset_id"].as_integer() == dataset_id)
            .where(BackgroundTask.meta_data["operation"].as_string() == operation)
            .order_by(BackgroundTask.created_at.desc())
            .limit(1)
        )
        result = await self.db.execute(query)
        return result.scalar_one_or_none()
