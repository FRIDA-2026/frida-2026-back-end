from fastapi import APIRouter
from app.api.v1.dependencies.auth import CurrentUser

from app.api.v1.dependencies.services import TaskServiceDep

router = APIRouter()

@router.get("/{task_id}", summary="Get Task Status", description="Retrieves the status of a specific task by its ID.")
async def get_task(
    task_id: str, 
    current_user: CurrentUser,
    task_service: TaskServiceDep):
    """
    Retrieves a specific task by its ID.
    """
    return await task_service.get_task_status(task_id, current_user)