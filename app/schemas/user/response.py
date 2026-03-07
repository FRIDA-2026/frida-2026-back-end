from pydantic import BaseModel, EmailStr, Field, ConfigDict
from typing import Optional


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    first_name: str = Field(..., min_length=1, max_length=50)
    middle_name: Optional[str] = Field(None, min_length=1, max_length=50)
    last_name: str = Field(..., min_length=1, max_length=50)

class MessageResponse(BaseModel):
    message: str