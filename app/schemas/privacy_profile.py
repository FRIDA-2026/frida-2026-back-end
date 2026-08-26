from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.privacy_profile import PrivacyLevel


class PrivacyProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    level: PrivacyLevel
    strategy_params: dict[str, Any]
    is_builtin: bool
    is_active: bool
    owner_id: int | None = None
    created_at: datetime
    updated_at: datetime
