from app.repositories.user import UserRepository
from app.schemas.auth.response import TokenResponse
from app.core.security import (
    verify_password, 
    create_access_token, 
    create_refresh_token
)
from app.core.exceptions import AuthenticationException
from app.core.config import settings

class AuthService:
    def __init__(self, repository: UserRepository):
        self.repository = repository

    async def authenticate_user(self, email: str, password: str) -> TokenResponse:
        user = await self.repository.get_by_email(email)

        if not user or not verify_password(password, user.hashed_password):
            raise AuthenticationException("Invalid email or password")
        
        if not user.is_active:
            raise AuthenticationException("Invalid email or password") # don't reveal that the user exists but is inactive
        
        access_token = create_access_token(subject=str(user.id), role=user.role)
        refresh_token = create_refresh_token(subject=str(user.id))
        
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60 # convert minutes to seconds
        )