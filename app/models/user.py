import enum
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, String
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import BaseModel

if TYPE_CHECKING:
    from .certificate import Certificate
    from .dataset import Dataset
    from .privacy_profile import PrivacyProfile


class UserRole(enum.StrEnum):
    ADMIN = "ADMIN"
    CLIENT = "CLIENT"


class UserStatus(enum.StrEnum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"
    DELETED = "DELETED"


class User(BaseModel):
    __tablename__ = "users"

    # Mandatory fields
    first_name: Mapped[str] = mapped_column(String(50), nullable=False)
    middle_name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    last_name: Mapped[str] = mapped_column(String(50), nullable=False)

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)

    # Password reset
    security_question: Mapped[str] = mapped_column(String(255), nullable=False)
    hashed_security_answer: Mapped[str] = mapped_column(String(255), nullable=False)

    # Access control
    role: Mapped[UserRole] = mapped_column(SQLAlchemyEnum(UserRole), default=UserRole.CLIENT, nullable=False)
    status: Mapped[UserStatus] = mapped_column(SQLAlchemyEnum(UserStatus), default=UserStatus.PENDING, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    # relationships
    datasets: Mapped[list["Dataset"]] = relationship("Dataset", back_populates="uploaded_by")
    certificates: Mapped[list["Certificate"]] = relationship("Certificate", back_populates="owner")
    privacy_profiles: Mapped[list["PrivacyProfile"]] = relationship("PrivacyProfile", back_populates="owner")
