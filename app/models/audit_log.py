from sqlalchemy import String, Integer, JSON, ForeignKey, Enum as SQLAlchemyEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import Optional, Any, Dict, TYPE_CHECKING
import enum

from .base import BaseModel

# Avoid circular imports for type hinting
if TYPE_CHECKING:
    from .user import User

class AuditAction(str, enum.Enum):
    """Defines the types of actions that can be audited."""
    DATASET_HARD_DELETE = "DATASET_HARD_DELETE"
    # Future actions can be added here (e.g., DATASET_CREATED, USER_DELETED)

class AuditLog(BaseModel):
    __tablename__ = "audit_logs"

    # What happened
    action: Mapped[AuditAction] = mapped_column(
        SQLAlchemyEnum(AuditAction), index=True, nullable=False
    )
    
    # Who did it (Linking to the user who triggered the action)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), index=True, nullable=False
    )
    
    # What was affected
    target_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    target_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    
    # Extra context (e.g., file size, reason, etc.)
    details: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    # Relationships
    user: Mapped["User"] = relationship("User")