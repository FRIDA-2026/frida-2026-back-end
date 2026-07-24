from typing import Literal

from pydantic import BaseModel

from app.models.user import UserRole


class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class TokenPayload(BaseModel):
    sub: str
    role: UserRole | None = None
    type: Literal["access", "refresh", "email_verification", "password_reset"]
    jti: str | None = None
    iat: int | None = None
    exp: int | None = None
