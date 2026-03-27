from sqlalchemy import (
    String, 
    Text, 
    CheckConstraint, 
    Table,
    Column,
    ForeignKey
)
from sqlalchemy.orm import (
    Mapped, 
    mapped_column, 
    validates,
    relationship
)
from typing import Optional, List, TYPE_CHECKING
import sqlalchemy.types as types

from app.models.base import BaseModel
from app.core.database import Base
from app.core.exceptions import DatasetValidationException

if TYPE_CHECKING:
    from .user import User


dataset_owners = Table(
    "dataset_owners",
    Base.metadata,
    Column("owner_id", ForeignKey("owners.id", ondelete="CASCADE"), primary_key=True),
    Column("dataset_id", ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True),
)


class CommaSeparatedList(types.TypeDecorator):
    """
    Converts List[str] to a comma-separated string for storage.
    """
    impl = types.Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        # When saved in the database: ['a', 'b'] -> "a,b"
        if value is not None and isinstance(value, list):
            return ",".join(value)
        return value
    
    def process_result_value(self, value, dialect):
        # When loaded from the database: "a,b" -> ['a', 'b']
        if value is not None:
            return value.split(",")
        return []


class Dataset(BaseModel):
    __tablename__ = "datasets"

    __table_args__ = (
        CheckConstraint("keywords_number >= 3", name="check_keywords_number"),
    )

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    abstract: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[List[str]] = mapped_column(CommaSeparatedList,nullable=False)
    keywords_number: Mapped[int] = mapped_column(nullable=False)
    owners_number: Mapped[int] = mapped_column(nullable=False)
    image_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    uploaded_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    is_deleted: Mapped[bool] = mapped_column(default=False, nullable=False)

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