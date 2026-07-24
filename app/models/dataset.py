from sqlalchemy import (
    String,
    Text,
    Table,
    Column,
    ForeignKey,
    JSON,
    Enum as SQLAlchemyEnum
)
from sqlalchemy.orm import (
    Mapped, 
    mapped_column, 
    validates,
    relationship
)
from typing import Optional, List, TYPE_CHECKING
from enum import Enum

from app.models.base import BaseModel
from app.core.database import Base
from app.core.exceptions import DatasetValidationException

if TYPE_CHECKING:
    from .user import User


class DatasetStatus(str, Enum):
    """Dataset lifecycle statuses."""
    METADATA_ONLY = "METADATA_ONLY"  # Only metadata, no CSV file
    PROCESSING = "PROCESSING"  # CSV uploaded, currently being processed
    PROCESSED = "PROCESSED"  # CSV processed and anonymized


dataset_owners = Table(
    "dataset_owners",
    Base.metadata,
    Column("owner_id", ForeignKey("owners.id", ondelete="CASCADE"), primary_key=True),
    Column("dataset_id", ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True),
)


class Dataset(BaseModel):
    __tablename__ = "datasets"

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    abstract: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[List[str]] = mapped_column(JSON, nullable=False)
    keywords_number: Mapped[int] = mapped_column(nullable=False)
    owners_number: Mapped[int] = mapped_column(nullable=False)
    image_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    is_deleted: Mapped[bool] = mapped_column(default=False, nullable=False)
    status: Mapped[DatasetStatus] = mapped_column(
        SQLAlchemyEnum(DatasetStatus, name="datasetstatus"), default=DatasetStatus.METADATA_ONLY, nullable=False
    )  # Dataset lifecycle status
    file_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)  # Path to processed CSV file for auditing
    anonymization_algorithm: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Relationships
    owners: Mapped[List["Owner"]] = relationship(
        "Owner",
        secondary=dataset_owners,
        back_populates="datasets"
    )

    uploaded_by: Mapped["User"] = relationship("User", back_populates="datasets")

    @validates("keywords")
    def validate_keywords(self, key, value):
        if not value or len(value) < 3:
            raise DatasetValidationException("Minimum 3 keywords required")
        self.keywords_number = len(value) # Update keywords_number based on the length of the keywords list
        return value


class Owner(BaseModel):
    __tablename__ = "owners"

    first_name: Mapped[str] = mapped_column(String(50), nullable=False)
    last_name: Mapped[str] = mapped_column(String(50), nullable=False)
    orcid_id: Mapped[Optional[str]] = mapped_column(String(19), unique=True, nullable=True)

    # Relationships
    datasets: Mapped[List["Dataset"]] = relationship(
        "Dataset",
        secondary=dataset_owners,
        back_populates="owners"
    )

    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)