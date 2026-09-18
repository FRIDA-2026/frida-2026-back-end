from app.core.exceptions import EntityNotFoundException, PermissionDeniedException
from app.models.background_task import TaskStatus
from app.repositories.background_task import BackgroundTaskRepository


class TaskService:
    def __init__(self, repository: BackgroundTaskRepository):
        self.repository = repository

    async def get_task_status(self, task_id: str, current_user):
        """
        Retrieves the status of a specific task by its ID.
        If the task doesn't exist in the database, throws 404 error.
        If the task exists but doesn't belong to current_user, throws 403 error.
        If the task exists, returns its current status and result.
        """
        db_task = await self.repository.get_by_task_id(task_id)

        if not db_task:
            raise EntityNotFoundException(f"Task with ID {task_id}")

        # a task can only be read by the user who owns it
        owner_id = (db_task.meta_data or {}).get("user_id")
        if owner_id != current_user.id:
            raise PermissionDeniedException("You don't have permission to access this task.")

        if db_task.status == TaskStatus.FAILURE.value:
            task_result = db_task.error_message
        elif db_task.status == TaskStatus.SUCCESS.value:
            task_result = (db_task.meta_data or {}).get("result")
        else:
            task_result = None

        return {
            "task_id": task_id,
            "type": db_task.task_type,
            "status": db_task.status,
            "result": task_result,
            "meta_data": db_task.meta_data,
            "timing": (db_task.meta_data or {}).get("timing"),
        }
