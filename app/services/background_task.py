from celery.result import AsyncResult

from app.core.celery_app import celery_app
from app.repositories.background_task import BackgroundTaskRepository
from app.core.exceptions import EntityNotFoundException


class TaskService:
    def __init__(self, repository: BackgroundTaskRepository):
        self.repository = repository

    async def get_task_status(self, task_id: str):
        """
        Retrieves the status of a specific task by its ID.
        If the task doesn't exist in the database, throws 404 error.
        If the task exists, returns its current status and result.
        """
        # async query to check if task exists in the database
        db_task = await self.repository.get_by_task_id(task_id)

        if not db_task:
            raise EntityNotFoundException(f"Task with ID {task_id}")
        
        # Look up the task status from Celery
        result = AsyncResult(task_id, app=celery_app)
        current_status = result.status if result.status != "PENDING" else db_task.status

        if current_status != db_task.status:
            db_task.status = current_status
            if result.failed():
                db_task.error_message = str(result.result)
            await self.repository.db.commit()

        return {
            "task_id": task_id,
            "type": db_task.task_type,
            "status": current_status,
            "result": result.result if result.ready() else None
        }