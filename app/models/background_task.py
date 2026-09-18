from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class TaskType(StrEnum):
    """Types of background tasks."""

    ANONYMIZATION = "anonymization"
    DOWNLOAD = "download"
    EMAIL_SENDING = "email_sending"


class TaskStatus(StrEnum):
    """Task statuses for Celery tasks."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


class BackgroundTask(BaseModel):
    __tablename__ = "background_tasks"

    task_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, nullable=False)
    task_type: Mapped[str] = mapped_column(String(50), nullable=False)  # e.g., "anonymization", "email_sending"
    status: Mapped[str] = mapped_column(String(50), default=TaskStatus.PENDING.value, nullable=False)
    # additional info like dataset_id, user_id
    meta_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
