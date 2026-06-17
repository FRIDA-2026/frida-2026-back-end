from pydantic import BaseModel, EmailStr, Field, model_validator, field_validator
from typing import Optional
import re

def validate_password_strength(v: str) -> str:
    errors = []

    if not re.search(r"[A-Z]", v):
        errors.append("at least one uppercase letter")
    if not re.search(r"[a-z]", v):
        errors.append("at least one lowercase letter")
    if not re.search(r"\d", v):
        errors.append("at least one number")
    if not re.search(r"[!@#$%^&*(),.?\":{}|<>]", v):
        errors.append("at least one special character (!@#$%^&*...)")

    if errors:
        raise ValueError(f"Password must contain: {', '.join(errors)}")

    return v

class UserCreate(BaseModel):
    email: EmailStr
    first_name: str = Field(..., min_length=2, max_length=50)
    middle_name: Optional[str] = Field(None, max_length=50)
    last_name: str = Field(..., min_length=2, max_length=50)
    password: str = Field(..., min_length=8, max_length=128)
    password_confirmation: str
    security_question: str = Field(..., min_length=5, max_length=255)
    security_answer: str = Field(..., min_length=2, max_length=128)
    
    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return validate_password_strength(v)
    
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

class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=8, max_length=128)
    new_password_confirmation: str
    
    @field_validator("new_password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return validate_password_strength(v)
    
    @model_validator(mode="after")
    def verify_password_match(self):
        if self.new_password != self.new_password_confirmation:
            raise ValueError("Passwords do not match")
        return self