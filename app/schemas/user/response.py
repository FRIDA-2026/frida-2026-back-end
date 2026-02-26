from pydantic import BaseModel, EmailStr, Field


class UserProfileResponse(BaseModel):
    id: int
    email: EmailStr
    first_name: str = Field(..., min_length=1, max_length=50)
    middle_name: str = Field(..., min_length=1, max_length=50)
    last_name: str = Field(..., min_length=1, max_length=50)
    security_question: str = Field(..., min_length=1, max_length=255)

    class Config:
        from_attributes = True