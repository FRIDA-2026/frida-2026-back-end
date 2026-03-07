from pydantic import BaseModel, EmailStr, Field, model_validator
from typing import Optional

class UserCreate(BaseModel):
    email: EmailStr
    first_name: str = Field(..., min_length=1, max_length=50)
    middle_name: Optional[str] = Field(None, max_length=50)
    last_name: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=8)
    password_confirmation: str
    security_question: str
    security_answer: str

    @model_validator(mode="after")
    def verify_password_match(self):
        if self.password != self.password_confirmation:
            raise ValueError("Passwords do not match")
        return self


class UserUpdate(BaseModel):
    model_config = {
        "extra": "forbid",
    }

    first_name: Optional[str] = Field(None, min_length=2, max_length=50)
    middle_name: Optional[str] = Field(None, min_length=2, max_length=50)
    last_name: Optional[str] = Field(None, min_length=2, max_length=50)