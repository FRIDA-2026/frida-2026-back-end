from app.repositories.user import UserRepository
from app.schemas.auth.response import TokenResponse
from app.core.security import (
    verify_password, 
    create_access_token, 
    create_refresh_token,
    verify_token
)
from app.core.exceptions import AuthenticationException
from app.core.config import settings
from app.models.user import UserStatus

class AuthService:
    def __init__(self, repository: UserRepository):
        self.repository = repository

    async def authenticate_user(self, email: str, password: str) -> TokenResponse:
        user = await self.repository.get_by_email(email)

        if not user or not verify_password(password, user.hashed_password):
            raise AuthenticationException("Invalid email or password")
        
        if user.status == UserStatus.PENDING:
            raise AuthenticationException("Account not activated. Please check your email.")
        
        if user.status in (UserStatus.DISABLED, UserStatus.DELETED):
            raise AuthenticationException("Account is inactive. Please contact support.")
        
        if user.status != UserStatus.ACTIVE:
            raise AuthenticationException("Invalid email or password") # don't reveal that the user exists but is inactive
        
        access_token = create_access_token(subject=str(user.id), role=user.role)
        refresh_token = create_refresh_token(subject=str(user.id))
        
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            access_token_expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60, # convert minutes to seconds
            refresh_token_expires_in=settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60,
            role=user.role
        )
    
    async def refresh_access_token(self, refresh_token: str) -> TokenResponse:
        # strict validation
        payload = verify_token(
            refresh_token,
            settings.REFRESH_TOKEN_SECRET_KEY,
            expected_type="refresh"
        )

        # user integrity check in the database
        user = await self.repository.get_by_id(int(payload.sub))
        if not user or user.status != UserStatus.ACTIVE:
            raise AuthenticationException("Could not validate credentials")
        
        # token rotation
        new_access_token = create_access_token(subject=str(user.id), role=user.role)
        new_refresh_token = create_refresh_token(subject=str(user.id))

        return TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            token_type="bearer",
            access_token_expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            refresh_token_expires_in=settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60,
            role=user.role
        )