from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy import Enum as SQLAlchemyEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from .user import User


class PrivacyLevel(StrEnum):
    HIGH_PRIVACY = "HIGH_PRIVACY"
    BALANCED = "BALANCED"
    HIGH_UTILITY = "HIGH_UTILITY"


class PrivacyProfile(BaseModel):
    __tablename__ = "privacy_profiles"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    level: Mapped[PrivacyLevel] = mapped_column(
        SQLAlchemyEnum(PrivacyLevel, name="privacylevel"), default=PrivacyLevel.BALANCED, nullable=False
    )
    strategy_params: Mapped[dict[str, Any]] = mapped_column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    is_builtin: Mapped[bool] = mapped_column(default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)

    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    owner: Mapped["User | None"] = relationship("User", back_populates="privacy_profiles")
