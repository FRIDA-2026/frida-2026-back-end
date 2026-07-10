from pydantic import BaseModel
from typing import Literal, Optional
from app.models.user import UserRole

class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"

class TokenPayload(BaseModel):
    sub: str  
    role: Optional[UserRole] = None
    type: Literal["access", "refresh", "email_verification", "password_reset"]
    jti: Optional[str] = None
    iat: Optional[int] = None
    exp: Optional[int] = None