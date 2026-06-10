from sqlalchemy import String, JSON
from sqlalchemy.orm import Mapped, mapped_column
from typing import Optional, Any, Dict
from enum import Enum

from app.models.base import BaseModel


class TaskType(str, Enum):
    """Types of background tasks."""
    ANONYMIZATION = "anonymization"
    EMAIL_SENDING = "email_sending"


class TaskStatus(str, Enum):
    """Task statuses for Celery tasks."""
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


class BackgroundTask(BaseModel):
    __tablename__ = "background_tasks"

    task_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, nullable=False)
    task_type: Mapped[str] = mapped_column(String(50), nullable=False) # e.g., "anonymization", "email_sending"
    status: Mapped[str] = mapped_column(String(50), default=TaskStatus.PENDING.value, nullable=False)
    meta_data: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True) # additional info like dataset_id, user_id
    error_message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)