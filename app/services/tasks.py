from celery.result import AsyncResult

from app.core.celery_app import celery_app


class TaskService:
    def get_task_status(self, task_id: str):
        """
        Retrieves the status of a specific task by its ID.
        """
        result = AsyncResult(task_id, app=celery_app)
        return {
            "task_id": task_id,
            "status": result.status,
            "result": result.result if result.ready() else None
        }