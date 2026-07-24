from datetime import datetime
from enum import Enum
import uuid
from typing import Optional, TYPE_CHECKING

from sqlalchemy import (
    String,
    ForeignKey,
    DateTime,
    func,
    Enum as SQLAlchemyEnum
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.dataset import Dataset


class CertificateType(str, Enum):
    ANONYMIZATION = "ANONYMIZATION"
    DELETION = "DELETION"


class CertificateStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILURE = "FAILURE"


class Certificate(BaseModel):
    __tablename__ = "certificates"

    dataset_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("datasets.id", ondelete="SET NULL"),
        nullable=True,
        index=True
    )
    dataset_name: Mapped[str] = mapped_column(String(255), nullable=False)
    
    certificate_type: Mapped[CertificateType] = mapped_column(
        SQLAlchemyEnum(CertificateType, name="certificatetype"),
        nullable=False,
        index=True
    )
    
    algorithm: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    
    execution_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=func.now(),
        nullable=False
    )
    
    status: Mapped[CertificateStatus] = mapped_column(
        SQLAlchemyEnum(CertificateStatus, name="certificatestatus"),
        default=CertificateStatus.PENDING,
        nullable=False
    )
    
    hash_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    
    certificate_identifier: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
        default=lambda: str(uuid.uuid4())
    )
    
    pdf_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    
    owner_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True
    )

    # Relationships
    dataset: Mapped[Optional["Dataset"]] = relationship("Dataset")
    owner: Mapped["User"] = relationship("User", back_populates="certificates")
