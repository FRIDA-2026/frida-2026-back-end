from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from .dataset import Dataset
    from .peer import Peer
    from .user import User


class HubJobStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    AWAITING_ACCEPTANCE = "AWAITING_ACCEPTANCE"


class HubBatchStatus(StrEnum):
    PENDING = "PENDING"
    ASSIGNED = "ASSIGNED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class HubJob(BaseModel):
    __tablename__ = "hub_jobs"

    dataset_id: Mapped[int] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    method: Mapped[str] = mapped_column(String(100), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    columns: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    constraints: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[HubJobStatus] = mapped_column(
        SQLAlchemyEnum(HubJobStatus, name="hubjobstatus"),
        default=HubJobStatus.PENDING,
        nullable=False,
    )
    total_batches: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completed_batches: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lease_seconds: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    encryption_token: Mapped[str] = mapped_column(String(36), nullable=False)
    raw_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    output_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    meta_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    dataset: Mapped["Dataset"] = relationship("Dataset")
    owner: Mapped["User"] = relationship("User")
    batches: Mapped[list["HubBatch"]] = relationship("HubBatch", back_populates="job")


class HubBatch(BaseModel):
    __tablename__ = "hub_batches"

    job_id: Mapped[int] = mapped_column(
        ForeignKey("hub_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[HubBatchStatus] = mapped_column(
        SQLAlchemyEnum(HubBatchStatus, name="hubbatchstatus"),
        default=HubBatchStatus.PENDING,
        nullable=False,
    )
    assigned_peer_id: Mapped[int | None] = mapped_column(
        ForeignKey("peers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    raw_file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    result_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    retries: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    job: Mapped["HubJob"] = relationship("HubJob", back_populates="batches")
    assigned_peer: Mapped["Peer | None"] = relationship("Peer")
