import enum
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, ForeignKey, Integer, String
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import BaseModel

# Avoid circular imports for type hinting
if TYPE_CHECKING:
    from .user import User


class AuditAction(enum.StrEnum):
    """Defines the types of actions that can be audited."""

    DATASET_HARD_DELETE = "DATASET_HARD_DELETE"
    # Future actions can be added here (e.g., DATASET_CREATED, USER_DELETED)


class AuditLog(BaseModel):
    __tablename__ = "audit_logs"

    # What happened
    action: Mapped[AuditAction] = mapped_column(SQLAlchemyEnum(AuditAction), index=True, nullable=False)

    # Who did it (Linking to the user who triggered the action)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True, nullable=False)

    # What was affected
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Extra context (e.g., file size, reason, etc.)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    # Relationships
    user: Mapped["User"] = relationship("User")
