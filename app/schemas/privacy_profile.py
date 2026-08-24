from enum import Enum
from pydantic import BaseModel, ConfigDict

# Alinhando com os níveis exibidos no UI do front-end
class PrivacyLevelEnum(str, Enum):
    high_privacy = "high_privacy"
    balanced = "balanced"
    high_utility = "high_utility"

class PrivacyProfileResponse(BaseModel):
    id: int
    name: str
    level: PrivacyLevelEnum | None  # Permite nulo para o modo Expert
    
    model_config = ConfigDict(from_attributes=True)