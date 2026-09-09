from typing import Any

from pydantic import BaseModel


class TaskStatusResponse(BaseModel):
    """Status of a background processing task (GET /tasks/{task_id})."""

    task_id: str
    type: str
    status: str
    result: Any | None = None
    meta_data: dict[str, Any] | None = None


class ActiveTaskResponse(BaseModel):
    """Active (or most recent) processing task for a dataset."""

    task_id: str | None = None
    status: str | None = None
    meta_data: dict[str, Any] | None = None
