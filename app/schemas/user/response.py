from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr

from app.models.user import UserRole, UserStatus


class UserGetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    first_name: str
    middle_name: str | None = None
    last_name: str
    role: UserRole
    status: UserStatus


class AdminUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    first_name: str
    middle_name: str | None = None
    last_name: str
    role: UserRole
    status: UserStatus
    deleted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
