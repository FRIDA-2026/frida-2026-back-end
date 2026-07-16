from sqlalchemy import String, Enum as SQLAlchemyEnum, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import Optional
from datetime import datetime
from typing import List, TYPE_CHECKING
import enum

from .base import BaseModel

if TYPE_CHECKING:
    from .dataset import Dataset
    from .certificate import Certificate

class UserRole(str, enum.Enum):
    ADMIN = "ADMIN"
    CLIENT = "CLIENT"

class UserStatus(str, enum.Enum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"
    DELETED = "DELETED"

class User(BaseModel):
    __tablename__ = "users"

    # Mandatory fields
    first_name: Mapped[str] = mapped_column(String(50), nullable=False)
    middle_name: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    last_name: Mapped[str] = mapped_column(String(50), nullable=False)

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)

    # Password reset
    security_question: Mapped[str] = mapped_column(String(255), nullable=False)
    hashed_security_answer: Mapped[str] = mapped_column(String(255), nullable=False)

    # Access control
    role: Mapped[UserRole] = mapped_column(
        SQLAlchemyEnum(UserRole), default=UserRole.CLIENT, nullable=False
    )
    status: Mapped[UserStatus] = mapped_column(
        SQLAlchemyEnum(UserStatus), default=UserStatus.PENDING, nullable=False
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), nullable=True, default=None
    )

    # relationships
    datasets: Mapped[List["Dataset"]] = relationship("Dataset", back_populates="uploaded_by")
    certificates: Mapped[List["Certificate"]] = relationship("Certificate", back_populates="owner")
