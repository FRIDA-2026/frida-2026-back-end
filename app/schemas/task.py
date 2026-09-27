from typing import Any

from pydantic import BaseModel


class TaskTimingResponse(BaseModel):
    job_id: str
    dataset_id: int
    start: str
    end: str | None = None
    duration_ms: float | None = None
    overhead_ms: float | None = None
    outcome: str | None = None
    algorithm: str | None = None
    params: dict[str, Any] | None = None
    format: str | None = None
    source_job_id: str | None = None
    source_upload_job_id: str | None = None
    input_size_bytes: int | None = None
    bytes_sent: int | None = None
    encryption_enabled: bool | None = None
    phases: dict[str, dict[str, Any]]


class TaskStatusResponse(BaseModel):
    task_id: str
    type: str
    status: str
    result: dict[str, Any] | str | None
    meta_data: dict[str, Any] | None
    timing: TaskTimingResponse | None = None


class ActiveTaskResponse(BaseModel):
    """Active or most recent processing task for a dataset."""

    task_id: str | None = None
    status: str | None = None
    meta_data: dict[str, Any] | None = None
